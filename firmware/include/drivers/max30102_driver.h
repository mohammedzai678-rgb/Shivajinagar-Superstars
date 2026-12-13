#pragma once

#include <Wire.h>
#include <cstddef>
#include <cstdint>
#include "drivers/driver_status.h"

namespace hw2_drivers {

struct Max30102Sample {
    uint32_t red = 0;  // 18-bit unsigned [0..262143]
    uint32_t ir  = 0;  // 18-bit unsigned [0..262143]
};

class Max30102Driver {
public:
    static constexpr uint8_t kDefaultAddress = 0x57;
    static constexpr uint8_t kExpectedPartId = 0x15;

    explicit Max30102Driver(TwoWire& bus, uint8_t addr = kDefaultAddress)
        : bus_(bus), addr_(addr) {}

    // Verifies PART_ID == 0x15, resets IC, and configures 100 Hz effective SpO2 dual-LED mode
    DriverStatus begin(uint8_t red_led_pa = 0x24, uint8_t ir_led_pa = 0x24);

    // Live presence & PART_ID verification
    DriverStatus checkPresence();

    // Reads all pending Red+IR frames from 32-deep FIFO (up to max_samples)
    DriverStatus readFifo(Max30102Sample* out_samples, size_t max_samples, size_t& out_count);

    // Reads internal die temperature in degrees Celsius
    DriverStatus readDieTemperatureC(float& out_temp_c);

    DriverStatus setShutdown(bool shutdown);
    DriverStatus setLedCurrents(uint8_t red_pa, uint8_t ir_pa);

    bool isConnected() const { return connected_; }
    uint8_t partId() const { return part_id_; }
    uint8_t revisionId() const { return rev_id_; }
    uint32_t errorCount() const { return error_count_; }
    DriverStatus lastStatus() const { return last_status_; }

private:
    void recordStatus(DriverStatus st);

    TwoWire& bus_;
    uint8_t addr_;
    bool connected_          = false;
    uint8_t part_id_         = 0x00;
    uint8_t rev_id_          = 0x00;
    uint8_t consec_failures_ = 0;
    uint32_t error_count_    = 0;
    DriverStatus last_status_ = DriverStatus::NOT_INITIALIZED;
};

}  // namespace hw2_drivers
