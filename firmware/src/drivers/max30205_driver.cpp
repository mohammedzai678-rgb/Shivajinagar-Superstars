#include "drivers/max30205_driver.h"

namespace hw2_drivers {

namespace {
constexpr uint8_t REG_TEMPERATURE = 0x00;  // 16-bit two's complement
constexpr uint8_t REG_CONFIG      = 0x01;  // 8-bit configuration
constexpr uint8_t REG_THYST       = 0x02;  // 16-bit hysteresis (default 75.0 C = 0x4B00)
constexpr uint8_t REG_TOS         = 0x03;  // 16-bit over-temp (default 80.0 C = 0x5000)
}  // namespace

void Max30205Driver::recordStatus(DriverStatus st) {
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

DriverStatus Max30205Driver::begin(uint8_t min_addr, uint8_t max_addr) {
    addr_found_ = false;
    for (uint8_t candidate = min_addr; candidate <= max_addr; ++candidate) {
        if (!i2cProbeAddress(bus_, candidate)) {
            continue;
        }
        // Verify THYST/TOS registers can be read (MAX30205 power-on defaults: THYST=75C, TOS=80C)
        uint8_t tos_buf[2] = {0, 0};
        if (i2cReadBytes(bus_, candidate, REG_TOS, tos_buf, 2) == DriverStatus::OK) {
            addr_ = candidate;
            addr_found_ = true;
            break;
        }
    }

    if (!addr_found_) {
        connected_ = false;
        recordStatus(DriverStatus::NOT_FOUND);
        return DriverStatus::NOT_FOUND;
    }

    // Write normal continuous conversion config (0x00: shutdown=0, comparator=0, normal data format=0)
    DriverStatus st = i2cWriteReg8(bus_, addr_, REG_CONFIG, 0x00);
    if (st != DriverStatus::OK) {
        recordStatus(st);
        return st;
    }

    float probe_c = 0.0f;
    return readTemperatureC(probe_c);
}

DriverStatus Max30205Driver::checkPresence() {
    if (!addr_found_) {
        return begin();
    }
    if (!i2cProbeAddress(bus_, addr_)) {
        recordStatus(DriverStatus::NOT_FOUND);
        return DriverStatus::NOT_FOUND;
    }
    uint8_t cfg = 0;
    DriverStatus st = i2cReadReg8(bus_, addr_, REG_CONFIG, cfg);
    recordStatus(st);
    return st;
}

DriverStatus Max30205Driver::readTemperatureC(float& out_temp_c) {
    if (!addr_found_) {
        return DriverStatus::NOT_INITIALIZED;
    }
    uint8_t raw_bytes[2] = {0, 0};
    DriverStatus st = i2cReadBytes(bus_, addr_, REG_TEMPERATURE, raw_bytes, 2);
    if (st != DriverStatus::OK) {
        recordStatus(st);
        return st;
    }

    // Guard against floating SDA stuck high (0xFFFF = -0.0039 C, but check config too if suspicious)
    const int16_t raw = static_cast<int16_t>((static_cast<uint16_t>(raw_bytes[0]) << 8) |
                                              static_cast<uint16_t>(raw_bytes[1]));
    const float temp_c = static_cast<float>(raw) * 0.00390625f;

    if (temp_c < -40.0f || temp_c > 85.0f) {
        recordStatus(DriverStatus::DATA_PLAUSIBILITY_ERR);
        return DriverStatus::DATA_PLAUSIBILITY_ERR;
    }

    out_temp_c = temp_c;
    recordStatus(DriverStatus::OK);
    return DriverStatus::OK;
}

DriverStatus Max30205Driver::setShutdown(bool shutdown) {
    if (!addr_found_) return DriverStatus::NOT_INITIALIZED;
    const uint8_t cfg = shutdown ? 0x01 : 0x00;
    DriverStatus st = i2cWriteReg8(bus_, addr_, REG_CONFIG, cfg);
    recordStatus(st);
    return st;
}

}  // namespace hw2_drivers
