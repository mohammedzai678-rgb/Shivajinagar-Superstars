#pragma once

#include <Arduino.h>
#include <cstdint>
#include "hw_config.h"

namespace hw2_drivers {

struct BatteryReading {
    uint16_t mv   = 0;
    uint8_t pct   = 0;
    bool charging = false;
    bool valid    = false;
};

class BatteryMonitor {
public:
    void begin() {
        pinMode(hw2_cfg::kPinBatteryAdc, INPUT);
        analogSetPinAttenuation(hw2_cfg::kPinBatteryAdc, ADC_11db);
#if HW2_ENABLE_CHRG_PIN
        pinMode(hw2_cfg::kPinChargeStatus, INPUT);
#endif
        initialized_ = true;
    }

    BatteryReading sample() {
        if (!initialized_) begin();

        // Average 8 factory-calibrated millivolt readings on ADC1_CH7 (works with Wi-Fi on)
        uint32_t sum_pin_mv = 0;
        for (int i = 0; i < 8; ++i) {
            sum_pin_mv += analogReadMilliVolts(hw2_cfg::kPinBatteryAdc);
        }
        const float pin_mv  = static_cast<float>(sum_pin_mv) / 8.0f;
        const float batt_mv = pin_mv * hw2_cfg::kBatteryDividerRatio;

        BatteryReading out{};
        if (batt_mv < 1000.0f) {
            // Divider not populated or USB-only bench run without LiPo connected
            out.mv    = static_cast<uint16_t>(batt_mv);
            out.pct   = 0;
            out.valid = false;
            return out;
        }

        if (!ema_ready_) {
            filtered_mv_ = batt_mv;
            ema_ready_   = true;
        } else {
            filtered_mv_ += 0.15f * (batt_mv - filtered_mv_);
        }

        out.mv    = static_cast<uint16_t>(filtered_mv_ + 0.5f);
        out.pct   = lipoMvToPercent(out.mv);
        out.valid = true;

#if HW2_ENABLE_CHRG_PIN
        // TP4056 CHRG# is active-low open-drain (requires external 100k pull-up on GPIO39)
        out.charging = (digitalRead(hw2_cfg::kPinChargeStatus) == LOW);
#else
        out.charging = (out.mv >= 4210);
#endif
        return out;
    }

    static uint8_t lipoMvToPercent(uint16_t mv) {
        if (mv <= 3250) return 0;
        if (mv >= 4180) return 100;
        // Piecewise-linear 1S LiPo discharge curve under light wearable load (~90 mA)
        struct Pt { uint16_t v; uint8_t p; };
        static constexpr Pt kCurve[] = {
            {3250, 0}, {3450, 10}, {3600, 25}, {3700, 45},
            {3800, 62}, {3900, 77}, {4020, 90}, {4180, 100}
        };
        for (size_t i = 1; i < sizeof(kCurve) / sizeof(kCurve[0]); ++i) {
            if (mv <= kCurve[i].v) {
                const float frac = static_cast<float>(mv - kCurve[i - 1].v) /
                                   static_cast<float>(kCurve[i].v - kCurve[i - 1].v);
                return static_cast<uint8_t>(kCurve[i - 1].p +
                                            frac * static_cast<float>(kCurve[i].p - kCurve[i - 1].p) + 0.5f);
            }
        }
        return 100;
    }

private:
    bool initialized_  = false;
    bool ema_ready_    = false;
    float filtered_mv_ = 0.0f;
};

}  // namespace hw2_drivers
