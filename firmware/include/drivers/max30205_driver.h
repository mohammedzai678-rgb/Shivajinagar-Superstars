#pragma once

#include <Wire.h>
#include <cstdint>
#include "drivers/driver_status.h"

namespace hw2_drivers {

// Register-level driver for MAX30205 Human Body (Wrist Skin) Temperature Sensor
// Auto-scans 0x48..0x4F on I2C-A (HARDWARE_AUDIT.md §3, item H3)
class Max30205Driver {
public:
    static constexpr uint8_t kMinAddress = 0x48;
    static constexpr uint8_t kMaxAddress = 0x4F;

    explicit Max30205Driver(TwoWire& bus) : bus_(bus) {}

    // Auto-scans 0x48..0x4F, verifies register plausibility, wakes sensor into continuous mode
    DriverStatus begin(uint8_t min_addr = kMinAddress, uint8_t max_addr = kMaxAddress);

    DriverStatus checkPresence();

    // Reads 16-bit signed temperature (LSB = 1/256 °C = 0.00390625 °C)
    DriverStatus readTemperatureC(float& out_temp_c);

    DriverStatus setShutdown(bool shutdown);

    bool isConnected() const { return connected_; }
    uint8_t address() const { return addr_; }
    uint32_t errorCount() const { return error_count_; }
    DriverStatus lastStatus() const { return last_status_; }

private:
    void recordStatus(DriverStatus st);

    TwoWire& bus_;
    uint8_t addr_            = 0x48;
    bool addr_found_         = false;
    bool connected_          = false;
    uint8_t consec_failures_ = 0;
    uint32_t error_count_    = 0;
    DriverStatus last_status_ = DriverStatus::NOT_INITIALIZED;
};

}  // namespace hw2_drivers
