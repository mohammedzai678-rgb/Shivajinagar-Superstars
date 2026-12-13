#include "drivers/ds3231_driver.h"
#include "hw2_protocol_ids.h"

namespace hw2_drivers {

namespace {
constexpr uint8_t REG_SECONDS  = 0x00;
constexpr uint8_t REG_CONTROL  = 0x0E;
constexpr uint8_t REG_STATUS   = 0x0F;
constexpr uint8_t REG_TEMP_MSB = 0x11;

uint8_t bcdToDec(uint8_t val) {
    return static_cast<uint8_t>((val >> 4) * 10 + (val & 0x0F));
}

uint8_t decToBcd(uint8_t val) {
    return static_cast<uint8_t>(((val / 10) << 4) | (val % 10));
}
}  // namespace

void Ds3231Driver::recordStatus(DriverStatus st) {
    last_status_ = st;
    if (st == DriverStatus::OK) {
        consec_failures_ = 0;
        connected_ = true;
    } else {
        ++error_count_;
        if (consec_failures_ < 255) ++consec_failures_;
        if (consec_failures_ >= 3) {
            connected_ = false;
        }
    }
}

DriverStatus Ds3231Driver::checkPresence() {
    if (!i2cProbeAddress(bus_, addr_)) {
        recordStatus(DriverStatus::NOT_FOUND);
        return DriverStatus::NOT_FOUND;
    }
    uint8_t status_reg = 0;
    DriverStatus st = i2cReadReg8(bus_, addr_, REG_STATUS, status_reg);
    if (st == DriverStatus::OK) {
        osf_set_ = ((status_reg & 0x80) != 0);
    }
    recordStatus(st);
    return st;
}

DriverStatus Ds3231Driver::begin() {
    DriverStatus st = checkPresence();
    if (st != DriverStatus::OK) {
        connected_ = false;
        return st;
    }

    // Ensure oscillator enabled on VBAT (EOSC# = 0), disable square-wave alarms by default
    uint8_t ctrl = 0;
    if (i2cReadReg8(bus_, addr_, REG_CONTROL, ctrl) == DriverStatus::OK) {
        ctrl &= ~0x80;  // Clear EOSC# bit 7 so oscillator runs on backup battery
        i2cWriteReg8(bus_, addr_, REG_CONTROL, ctrl);
    }

    int64_t dummy_epoch = 0;
    bool osf = true;
    return readUtcEpoch(dummy_epoch, osf);
}

DriverStatus Ds3231Driver::readUtcEpoch(int64_t& out_epoch_s, bool& out_osf) {
    uint8_t status_reg = 0;
    DriverStatus st = i2cReadReg8(bus_, addr_, REG_STATUS, status_reg);
    if (st != DriverStatus::OK) {
        recordStatus(st);
        return st;
    }
    osf_set_ = ((status_reg & 0x80) != 0);
    out_osf  = osf_set_;

    uint8_t buf[7];
    st = i2cReadBytes(bus_, addr_, REG_SECONDS, buf, sizeof(buf));
    if (st != DriverStatus::OK) {
        recordStatus(st);
        return st;
    }

    const int sec  = bcdToDec(buf[0] & 0x7F);
    const int min  = bcdToDec(buf[1] & 0x7F);
    int hour = 0;
    if ((buf[2] & 0x40) != 0) {
        // 12-hour mode
        hour = bcdToDec(buf[2] & 0x1F);
        if ((buf[2] & 0x20) != 0 && hour < 12) hour += 12;
        if ((buf[2] & 0x20) == 0 && hour == 12) hour = 0;
    } else {
        hour = bcdToDec(buf[2] & 0x3F);
    }

    const int day   = bcdToDec(buf[4] & 0x3F);
    const int month = bcdToDec(buf[5] & 0x1F);
    int year        = 2000 + bcdToDec(buf[6]);
    if ((buf[5] & 0x80) != 0) {
        year += 100;
    }

    if (month < 1 || month > 12 || day < 1 || day > 31 || hour > 23 || min > 59 || sec > 59) {
        recordStatus(DriverStatus::DATA_PLAUSIBILITY_ERR);
        return DriverStatus::DATA_PLAUSIBILITY_ERR;
    }

    hw2::UtcDateTime dt{year, month, day, hour, min, sec, 0};
    out_epoch_s = hw2::utcToEpochMs(dt) / 1000;
    recordStatus(DriverStatus::OK);
    return DriverStatus::OK;
}

DriverStatus Ds3231Driver::writeUtcEpoch(int64_t epoch_s) {
    if (epoch_s < 946684800LL) {  // Before 2000-01-01
        return DriverStatus::DATA_PLAUSIBILITY_ERR;
    }

    const hw2::UtcDateTime dt = hw2::epochMsToUtc(epoch_s * 1000);
    const uint8_t yr_offset   = static_cast<uint8_t>((dt.year >= 2000) ? ((dt.year - 2000) % 100) : 0);
    const uint8_t century_bit = (dt.year >= 2100) ? 0x80 : 0x00;

    bus_.beginTransmission(addr_);
    bus_.write(REG_SECONDS);
    bus_.write(decToBcd(static_cast<uint8_t>(dt.second)));
    bus_.write(decToBcd(static_cast<uint8_t>(dt.minute)));
    bus_.write(decToBcd(static_cast<uint8_t>(dt.hour)));  // 24-hour mode (bit 6 = 0)
    bus_.write(0x01);                                     // Day-of-week unused (1..7)
    bus_.write(decToBcd(static_cast<uint8_t>(dt.day)));
    bus_.write(static_cast<uint8_t>(decToBcd(static_cast<uint8_t>(dt.month)) | century_bit));
    bus_.write(decToBcd(yr_offset));
    if (bus_.endTransmission(true) != 0) {
        recordStatus(DriverStatus::I2C_NACK);
        return DriverStatus::I2C_NACK;
    }

    // Clear Oscillator Stop Flag (bit 7 of REG_STATUS) now that valid UTC is written
    uint8_t status_reg = 0;
    DriverStatus st = i2cReadReg8(bus_, addr_, REG_STATUS, status_reg);
    if (st == DriverStatus::OK) {
        status_reg &= ~0x80;
        st = i2cWriteReg8(bus_, addr_, REG_STATUS, status_reg);
        if (st == DriverStatus::OK) {
            osf_set_ = false;
        }
    }
    recordStatus(st);
    return st;
}

DriverStatus Ds3231Driver::readTcxoTempC(float& out_temp_c) {
    uint8_t buf[2] = {0, 0};
    DriverStatus st = i2cReadBytes(bus_, addr_, REG_TEMP_MSB, buf, 2);
    if (st != DriverStatus::OK) {
        recordStatus(st);
        return st;
    }
    const int16_t signed_q2 = (static_cast<int16_t>(static_cast<int8_t>(buf[0])) << 2) |
                              static_cast<int16_t>(buf[1] >> 6);
    out_temp_c = static_cast<float>(signed_q2) * 0.25f;
    recordStatus(DriverStatus::OK);
    return DriverStatus::OK;
}

}  // namespace hw2_drivers
