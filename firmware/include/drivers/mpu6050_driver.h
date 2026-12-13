#pragma once

#include <Wire.h>
#include <cstdint>
#include "drivers/driver_status.h"

namespace hw2_drivers {

struct ImuSample {
    float ax_g   = 0.0f;
    float ay_g   = 0.0f;
    float az_g   = 0.0f;
    float gx_dps = 0.0f;
    float gy_dps = 0.0f;
    float gz_dps = 0.0f;
    float die_temp_c = 0.0f;
};

// Register-level driver for MPU6050 6-axis IMU on I2C-A (Wire @ GPIO32/33).
// AD0 low selects address 0x68. The DS3231 RTC also uses 0x68, so it must
// remain on the separate I2C-B bus (Wire1 @ GPIO25/26).
class Mpu6050Driver {
public:
    static constexpr uint8_t kDefaultAddress  = 0x68;
    static constexpr uint8_t kExpectedWhoAmI  = 0x68;

    explicit Mpu6050Driver(TwoWire& bus, uint8_t addr = kDefaultAddress)
        : bus_(bus), addr_(addr) {}

    // Verifies WHO_AM_I == 0x68 (accepts compatible 0x70/0x72 MPU6500 variants with diagnostic flag),
    // wakes device, configures +/-8g accel (4096 LSB/g), +/-500 dps gyro (65.5 LSB/dps), 20 Hz DLPF, 50 Hz rate.
    DriverStatus begin();

    DriverStatus checkPresence();

    // Burst-reads 14 bytes (ACCEL_XOUT_H .. GYRO_ZOUT_L) and scales to physical units
    DriverStatus readSample(ImuSample& out_sample);

    // Optional stationary gyro zero-rate offset calibration
    DriverStatus calibrateGyroBias(size_t num_samples = 40);

    bool isConnected() const { return connected_; }
    uint8_t address() const { return addr_; }
    uint8_t whoAmI() const { return who_am_i_; }
    uint32_t errorCount() const { return error_count_; }
    DriverStatus lastStatus() const { return last_status_; }

private:
    void recordStatus(DriverStatus st);

    TwoWire& bus_;
    uint8_t addr_;
    bool connected_          = false;
    uint8_t who_am_i_        = 0x00;
    float gyro_bias_x_       = 0.0f;
    float gyro_bias_y_       = 0.0f;
    float gyro_bias_z_       = 0.0f;
    uint8_t consec_failures_ = 0;
    uint32_t error_count_    = 0;
    DriverStatus last_status_ = DriverStatus::NOT_INITIALIZED;
};

}  // namespace hw2_drivers
