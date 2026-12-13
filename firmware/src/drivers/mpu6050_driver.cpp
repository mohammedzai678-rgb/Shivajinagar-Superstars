#include "drivers/mpu6050_driver.h"

namespace hw2_drivers {

namespace {
constexpr uint8_t REG_SMPLRT_DIV   = 0x19;
constexpr uint8_t REG_CONFIG       = 0x1A;
constexpr uint8_t REG_GYRO_CONFIG  = 0x1B;
constexpr uint8_t REG_ACCEL_CONFIG = 0x1C;
constexpr uint8_t REG_ACCEL_XOUT_H = 0x3B;
constexpr uint8_t REG_PWR_MGMT_1   = 0x6B;
constexpr uint8_t REG_WHO_AM_I     = 0x75;

constexpr float kAccelLsbPerG  = 4096.0f;  // +/- 8 g
constexpr float kGyroLsbPerDps = 65.5f;    // +/- 500 deg/s
}  // namespace

void Mpu6050Driver::recordStatus(DriverStatus st) {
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

DriverStatus Mpu6050Driver::checkPresence() {
    if (!i2cProbeAddress(bus_, addr_)) {
        recordStatus(DriverStatus::NOT_FOUND);
        return DriverStatus::NOT_FOUND;
    }
    uint8_t wai = 0;
    DriverStatus st = i2cReadReg8(bus_, addr_, REG_WHO_AM_I, wai);
    if (st != DriverStatus::OK) {
        recordStatus(st);
        return st;
    }
    who_am_i_ = wai;
    // Standard MPU6050 WHO_AM_I = 0x68. Keep the bus address configurable for
    // boards with AD0 strapped high, though the project uses 0x68 on Bus A.
    // Also accept 0x70 / 0x72 / 0x98 found on common GY-521 MPU6500/ICM drop-in breakouts.
    if (wai != kExpectedWhoAmI && wai != 0x70 && wai != 0x72 && wai != 0x98) {
        recordStatus(DriverStatus::WRONG_ID);
        return DriverStatus::WRONG_ID;
    }
    recordStatus(DriverStatus::OK);
    return DriverStatus::OK;
}

DriverStatus Mpu6050Driver::begin() {
    DriverStatus st = checkPresence();
    if (st != DriverStatus::OK) {
        connected_ = false;
        return st;
    }

    // Wake up from sleep and select PLL with X-axis gyroscope reference
    st = i2cWriteReg8(bus_, addr_, REG_PWR_MGMT_1, 0x01);
    if (st != DriverStatus::OK) { recordStatus(st); return st; }
    delay(15);

    // DLPF_CFG = 4 (20 Hz bandwidth, 1 kHz internal gyro output rate)
    st = i2cWriteReg8(bus_, addr_, REG_CONFIG, 0x04);
    if (st != DriverStatus::OK) { recordStatus(st); return st; }

    // Sample rate divider: 1000 Hz / (1 + 19) = 50 Hz
    st = i2cWriteReg8(bus_, addr_, REG_SMPLRT_DIV, 19);
    if (st != DriverStatus::OK) { recordStatus(st); return st; }

    // Gyro full-scale: +/- 500 dps (FS_SEL = 1 -> bits [4:3] = 01 -> 0x08)
    st = i2cWriteReg8(bus_, addr_, REG_GYRO_CONFIG, 0x08);
    if (st != DriverStatus::OK) { recordStatus(st); return st; }

    // Accel full-scale: +/- 8 g (AFS_SEL = 2 -> bits [4:3] = 10 -> 0x10) so >= 3g impacts never clip
    st = i2cWriteReg8(bus_, addr_, REG_ACCEL_CONFIG, 0x10);
    recordStatus(st);
    return st;
}

DriverStatus Mpu6050Driver::readSample(ImuSample& out_sample) {
    uint8_t buf[14];
    DriverStatus st = i2cReadBytes(bus_, addr_, REG_ACCEL_XOUT_H, buf, sizeof(buf));
    if (st != DriverStatus::OK) {
        recordStatus(st);
        return st;
    }

    auto toI16 = [&](size_t offset) -> int16_t {
        return static_cast<int16_t>((static_cast<uint16_t>(buf[offset]) << 8) |
                                     static_cast<uint16_t>(buf[offset + 1]));
    };

    const int16_t ax_raw = toI16(0);
    const int16_t ay_raw = toI16(2);
    const int16_t az_raw = toI16(4);
    const int16_t t_raw  = toI16(6);
    const int16_t gx_raw = toI16(8);
    const int16_t gy_raw = toI16(10);
    const int16_t gz_raw = toI16(12);

    out_sample.ax_g = static_cast<float>(ax_raw) / kAccelLsbPerG;
    out_sample.ay_g = static_cast<float>(ay_raw) / kAccelLsbPerG;
    out_sample.az_g = static_cast<float>(az_raw) / kAccelLsbPerG;

    out_sample.die_temp_c = (static_cast<float>(t_raw) / 340.0f) + 36.53f;

    out_sample.gx_dps = (static_cast<float>(gx_raw) / kGyroLsbPerDps) - gyro_bias_x_;
    out_sample.gy_dps = (static_cast<float>(gy_raw) / kGyroLsbPerDps) - gyro_bias_y_;
    out_sample.gz_dps = (static_cast<float>(gz_raw) / kGyroLsbPerDps) - gyro_bias_z_;

    recordStatus(DriverStatus::OK);
    return DriverStatus::OK;
}

DriverStatus Mpu6050Driver::calibrateGyroBias(size_t num_samples) {
    if (num_samples == 0) return DriverStatus::OK;
    gyro_bias_x_ = 0.0f;
    gyro_bias_y_ = 0.0f;
    gyro_bias_z_ = 0.0f;

    float sx = 0.0f, sy = 0.0f, sz = 0.0f;
    size_t valid = 0;
    for (size_t i = 0; i < num_samples; ++i) {
        ImuSample s{};
        if (readSample(s) == DriverStatus::OK) {
            // Only accept stationary samples
            if (std::fabs(s.gx_dps) < 15.0f && std::fabs(s.gy_dps) < 15.0f && std::fabs(s.gz_dps) < 15.0f) {
                sx += s.gx_dps;
                sy += s.gy_dps;
                sz += s.gz_dps;
                ++valid;
            }
        }
        delay(5);
    }
    if (valid >= num_samples / 2) {
        const float inv = 1.0f / static_cast<float>(valid);
        gyro_bias_x_ = sx * inv;
        gyro_bias_y_ = sy * inv;
        gyro_bias_z_ = sz * inv;
    }
    return last_status_;
}

}  // namespace hw2_drivers
