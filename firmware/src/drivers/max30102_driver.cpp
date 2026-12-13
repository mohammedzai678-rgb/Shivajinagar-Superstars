#include "drivers/max30102_driver.h"

namespace hw2_drivers {

namespace {
constexpr uint8_t REG_INTR_STATUS_1   = 0x00;
constexpr uint8_t REG_INTR_STATUS_2   = 0x01;
constexpr uint8_t REG_INTR_ENABLE_1   = 0x02;
constexpr uint8_t REG_INTR_ENABLE_2   = 0x03;
constexpr uint8_t REG_FIFO_WR_PTR     = 0x04;
constexpr uint8_t REG_OVF_COUNTER     = 0x05;
constexpr uint8_t REG_FIFO_RD_PTR     = 0x06;
constexpr uint8_t REG_FIFO_DATA       = 0x07;
constexpr uint8_t REG_FIFO_CONFIG     = 0x08;
constexpr uint8_t REG_MODE_CONFIG     = 0x09;
constexpr uint8_t REG_SPO2_CONFIG     = 0x0A;
constexpr uint8_t REG_LED1_PA         = 0x0C;  // Red LED pulse amplitude
constexpr uint8_t REG_LED2_PA         = 0x0D;  // IR LED pulse amplitude
constexpr uint8_t REG_DIE_TEMP_INT    = 0x1F;
constexpr uint8_t REG_DIE_TEMP_FRAC   = 0x20;
constexpr uint8_t REG_DIE_TEMP_CONFIG = 0x21;
constexpr uint8_t REG_REV_ID          = 0xFE;
constexpr uint8_t REG_PART_ID         = 0xFF;
}  // namespace

void Max30102Driver::recordStatus(DriverStatus st) {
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

DriverStatus Max30102Driver::checkPresence() {
    if (!i2cProbeAddress(bus_, addr_)) {
        recordStatus(DriverStatus::NOT_FOUND);
        return DriverStatus::NOT_FOUND;
    }
    uint8_t pid = 0;
    DriverStatus st = i2cReadReg8(bus_, addr_, REG_PART_ID, pid);
    if (st != DriverStatus::OK) {
        recordStatus(st);
        return st;
    }
    part_id_ = pid;
    if (pid != kExpectedPartId) {
        recordStatus(DriverStatus::WRONG_ID);
        return DriverStatus::WRONG_ID;
    }
    uint8_t rid = 0;
    if (i2cReadReg8(bus_, addr_, REG_REV_ID, rid) == DriverStatus::OK) {
        rev_id_ = rid;
    }
    recordStatus(DriverStatus::OK);
    return DriverStatus::OK;
}

DriverStatus Max30102Driver::begin(uint8_t red_led_pa, uint8_t ir_led_pa) {
    DriverStatus st = checkPresence();
    if (st != DriverStatus::OK) {
        connected_ = false;
        return st;
    }

    // Soft reset (bit 6 of MODE_CONFIG)
    st = i2cWriteReg8(bus_, addr_, REG_MODE_CONFIG, 0x40);
    if (st != DriverStatus::OK) {
        recordStatus(st);
        return st;
    }

    const uint32_t t0 = millis();
    uint8_t mode_reg = 0x40;
    while ((millis() - t0) < 100) {
        if (i2cReadReg8(bus_, addr_, REG_MODE_CONFIG, mode_reg) == DriverStatus::OK &&
            (mode_reg & 0x40) == 0) {
            break;
        }
        delay(2);
    }

    // Clear interrupt registers
    uint8_t dummy = 0;
    i2cReadReg8(bus_, addr_, REG_INTR_STATUS_1, dummy);
    i2cReadReg8(bus_, addr_, REG_INTR_STATUS_2, dummy);

    // FIFO_CONFIG: SMP_AVE = 010 (4x hardware averaging), FIFO_ROLLOVER_EN = 1, FIFO_A_FULL = 0x0F
    // 0b010_1_1111 = 0x5F
    st = i2cWriteReg8(bus_, addr_, REG_FIFO_CONFIG, 0x5F);
    if (st != DriverStatus::OK) { recordStatus(st); return st; }

    // SPO2_CONFIG: SPO2_ADC_RGE = 01 (4096 nA), SPO2_SR = 011 (400 sps -> /4 avg = 100 Hz output!),
    // LED_PW = 11 (411 us -> full 18-bit ADC resolution)
    // 0b0_01_011_11 = 0x2F
    st = i2cWriteReg8(bus_, addr_, REG_SPO2_CONFIG, 0x2F);
    if (st != DriverStatus::OK) { recordStatus(st); return st; }

    // LED currents (~0.2 mA/LSB; 0x24 = ~7.2 mA)
    st = setLedCurrents(red_led_pa, ir_led_pa);
    if (st != DriverStatus::OK) { recordStatus(st); return st; }

    // Clear FIFO pointers before enabling SpO2 mode
    i2cWriteReg8(bus_, addr_, REG_FIFO_WR_PTR, 0x00);
    i2cWriteReg8(bus_, addr_, REG_OVF_COUNTER, 0x00);
    i2cWriteReg8(bus_, addr_, REG_FIFO_RD_PTR, 0x00);

    // Enable A_FULL + PPG_RDY status bits
    i2cWriteReg8(bus_, addr_, REG_INTR_ENABLE_1, 0xC0);
    i2cWriteReg8(bus_, addr_, REG_INTR_ENABLE_2, 0x00);

    // MODE_CONFIG = 0x03 (SpO2 Red + IR active)
    st = i2cWriteReg8(bus_, addr_, REG_MODE_CONFIG, 0x03);
    recordStatus(st);
    return st;
}

DriverStatus Max30102Driver::readFifo(Max30102Sample* out_samples, size_t max_samples, size_t& out_count) {
    out_count = 0;
    if (!out_samples || max_samples == 0) return DriverStatus::OK;

    uint8_t ptrs[3] = {0, 0, 0};  // WR_PTR (0x04), OVF (0x05), RD_PTR (0x06)
    DriverStatus st = i2cReadBytes(bus_, addr_, REG_FIFO_WR_PTR, ptrs, 3);
    if (st != DriverStatus::OK) {
        recordStatus(st);
        return st;
    }

    const uint8_t wr  = ptrs[0] & 0x1F;
    const uint8_t ovf = ptrs[1] & 0x1F;
    const uint8_t rd  = ptrs[2] & 0x1F;

    size_t available = 0;
    if (ovf > 0) {
        available = 32;
    } else if (wr != rd) {
        available = (wr >= rd) ? static_cast<size_t>(wr - rd)
                               : static_cast<size_t>(32 + wr - rd);
    }

    if (available == 0) {
        recordStatus(DriverStatus::OK);
        return DriverStatus::OK;
    }

    const size_t to_read = (available < max_samples) ? available : max_samples;
    // Read in chunks of up to 4 frames (24 bytes) to fit ESP32 Wire 128-byte buffer comfortably
    size_t remaining = to_read;
    while (remaining > 0) {
        const size_t chunk = (remaining > 4) ? 4 : remaining;
        uint8_t raw[24];
        st = i2cReadBytes(bus_, addr_, REG_FIFO_DATA, raw, chunk * 6);
        if (st != DriverStatus::OK) {
            recordStatus(st);
            return st;
        }
        for (size_t i = 0; i < chunk; ++i) {
            const size_t base = i * 6;
            const uint32_t red = ((static_cast<uint32_t>(raw[base + 0]) << 16) |
                                  (static_cast<uint32_t>(raw[base + 1]) << 8)  |
                                   static_cast<uint32_t>(raw[base + 2])) & 0x03FFFFU;
            const uint32_t ir  = ((static_cast<uint32_t>(raw[base + 3]) << 16) |
                                  (static_cast<uint32_t>(raw[base + 4]) << 8)  |
                                   static_cast<uint32_t>(raw[base + 5])) & 0x03FFFFU;
            out_samples[out_count++] = Max30102Sample{red, ir};
        }
        remaining -= chunk;
    }

    recordStatus(DriverStatus::OK);
    return DriverStatus::OK;
}

DriverStatus Max30102Driver::readDieTemperatureC(float& out_temp_c) {
    DriverStatus st = i2cWriteReg8(bus_, addr_, REG_DIE_TEMP_CONFIG, 0x01);
    if (st != DriverStatus::OK) {
        recordStatus(st);
        return st;
    }
    const uint32_t t0 = millis();
    uint8_t cfg = 0x01;
    while ((millis() - t0) < 40) {
        if (i2cReadReg8(bus_, addr_, REG_DIE_TEMP_CONFIG, cfg) == DriverStatus::OK && (cfg & 0x01) == 0) {
            break;
        }
        delay(2);
    }
    uint8_t buf[2] = {0, 0};
    st = i2cReadBytes(bus_, addr_, REG_DIE_TEMP_INT, buf, 2);
    if (st != DriverStatus::OK) {
        recordStatus(st);
        return st;
    }
    const int8_t t_int = static_cast<int8_t>(buf[0]);
    const uint8_t t_frac = buf[1] & 0x0F;
    out_temp_c = static_cast<float>(t_int) + static_cast<float>(t_frac) * 0.0625f;
    recordStatus(DriverStatus::OK);
    return DriverStatus::OK;
}

DriverStatus Max30102Driver::setShutdown(bool shutdown) {
    uint8_t mode = 0;
    DriverStatus st = i2cReadReg8(bus_, addr_, REG_MODE_CONFIG, mode);
    if (st != DriverStatus::OK) {
        recordStatus(st);
        return st;
    }
    if (shutdown) mode |= 0x80;
    else          mode &= ~0x80;
    st = i2cWriteReg8(bus_, addr_, REG_MODE_CONFIG, mode);
    recordStatus(st);
    return st;
}

DriverStatus Max30102Driver::setLedCurrents(uint8_t red_pa, uint8_t ir_pa) {
    DriverStatus st = i2cWriteReg8(bus_, addr_, REG_LED1_PA, red_pa);
    if (st != DriverStatus::OK) return st;
    return i2cWriteReg8(bus_, addr_, REG_LED2_PA, ir_pa);
}

}  // namespace hw2_drivers
