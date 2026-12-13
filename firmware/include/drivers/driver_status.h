#pragma once

#include <Arduino.h>
#include <Wire.h>
#include <cstdint>
#include <vector>

namespace hw2_drivers {

enum class DriverStatus : uint8_t {
    OK = 0,
    NOT_FOUND,
    WRONG_ID,
    I2C_NACK,
    I2C_READ_SHORT,
    DATA_PLAUSIBILITY_ERR,
    NOT_INITIALIZED
};

inline const char* toString(DriverStatus st) {
    switch (st) {
        case DriverStatus::OK:                    return "OK";
        case DriverStatus::NOT_FOUND:             return "NOT_FOUND";
        case DriverStatus::WRONG_ID:              return "WRONG_ID";
        case DriverStatus::I2C_NACK:              return "I2C_NACK";
        case DriverStatus::I2C_READ_SHORT:        return "I2C_READ_SHORT";
        case DriverStatus::DATA_PLAUSIBILITY_ERR: return "DATA_PLAUSIBILITY_ERR";
        case DriverStatus::NOT_INITIALIZED:       return "NOT_INITIALIZED";
    }
    return "UNKNOWN";
}

inline bool i2cProbeAddress(TwoWire& bus, uint8_t addr) {
    bus.beginTransmission(addr);
    return (bus.endTransmission(true) == 0);
}

inline DriverStatus i2cWriteReg8(TwoWire& bus, uint8_t addr, uint8_t reg, uint8_t val) {
    bus.beginTransmission(addr);
    bus.write(reg);
    bus.write(val);
    if (bus.endTransmission(true) != 0) {
        return DriverStatus::I2C_NACK;
    }
    return DriverStatus::OK;
}

inline DriverStatus i2cReadBytes(TwoWire& bus, uint8_t addr, uint8_t reg, uint8_t* buf, size_t len) {
    bus.beginTransmission(addr);
    bus.write(reg);
    if (bus.endTransmission(false) != 0) {
        return DriverStatus::I2C_NACK;
    }
    const size_t got = bus.requestFrom(static_cast<uint16_t>(addr), static_cast<uint8_t>(len), true);
    if (got != len) {
        return DriverStatus::I2C_READ_SHORT;
    }
    for (size_t i = 0; i < len; ++i) {
        buf[i] = static_cast<uint8_t>(bus.read());
    }
    return DriverStatus::OK;
}

inline DriverStatus i2cReadReg8(TwoWire& bus, uint8_t addr, uint8_t reg, uint8_t& out) {
    return i2cReadBytes(bus, addr, reg, &out, 1);
}

inline std::vector<uint8_t> i2cScanBus(TwoWire& bus) {
    std::vector<uint8_t> found;
    for (uint8_t addr = 0x08; addr <= 0x77; ++addr) {
        if (i2cProbeAddress(bus, addr)) {
            found.push_back(addr);
        }
    }
    return found;
}

}  // namespace hw2_drivers
