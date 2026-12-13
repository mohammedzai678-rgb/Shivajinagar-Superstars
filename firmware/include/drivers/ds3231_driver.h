#pragma once

#include <Wire.h>
#include <cstdint>
#include "drivers/driver_status.h"

namespace hw2_drivers {

// Register-level driver for DS3231 TCXO Real-Time Clock on I2C-B (Wire1 @ GPIO25/26, 0x68)
// Checks Oscillator Stop Flag (OSF, bit 7 of Status Register 0x0F) per PROTOCOL.md §2.
class Ds3231Driver {
public:
    static constexpr uint8_t kDefaultAddress = 0x68;

    explicit Ds3231Driver(TwoWire& bus, uint8_t addr = kDefaultAddress)
        : bus_(bus), addr_(addr) {}

    DriverStatus begin();
    DriverStatus checkPresence();

    // Reads UTC epoch seconds and Oscillator Stop Flag (out_osf == true -> time_src = "rtc_unsynced")
    DriverStatus readUtcEpoch(int64_t& out_epoch_s, bool& out_osf);

    // Writes UTC epoch seconds to BCD registers and clears OSF flag -> time_src becomes "rtc"
    DriverStatus writeUtcEpoch(int64_t epoch_s);

    // Reads DS3231 internal TCXO temperature (0.25 C resolution) for diagnostics
    DriverStatus readTcxoTempC(float& out_temp_c);

    bool isConnected() const { return connected_; }
    bool oscillatorStopped() const { return osf_set_; }
    uint32_t errorCount() const { return error_count_; }
    DriverStatus lastStatus() const { return last_status_; }

private:
    void recordStatus(DriverStatus st);

    TwoWire& bus_;
    uint8_t addr_;
    bool connected_          = false;
    bool osf_set_            = true;
    uint8_t consec_failures_ = 0;
    uint32_t error_count_    = 0;
    DriverStatus last_status_ = DriverStatus::NOT_INITIALIZED;
};

}  // namespace hw2_drivers
