#include "hw2_motion.h"

#include <algorithm>
#include <cmath>

namespace hw2 {

namespace {
constexpr float kRadToDeg = 57.29577951308232f;

float wrapAngle180(float deg) {
    while (deg > 180.0f)  deg -= 360.0f;
    while (deg < -180.0f) deg += 360.0f;
    return deg;
}
}  // namespace

MotionProcessor::MotionProcessor(const MotionConfig& cfg) : cfg_(cfg) {
    reset();
}

void MotionProcessor::reset() {
    disconnected_          = false;
    g_initialized_         = false;
    g_est_                 = 1.0f;
    pitch_deg_             = 0.0f;
    roll_deg_              = 0.0f;
    has_gravity_ref_       = false;
    impact_in_tick_        = false;
    samples_in_tick_       = 0;

    adyn_ring_mg_.fill(0.0f);
    gyro_ring_dps_.fill(0.0f);
    gyro_x_ring_dps_.fill(0.0f);
    gyro_y_ring_dps_.fill(0.0f);
    gyro_z_ring_dps_.fill(0.0f);
    ring_head_  = 0;
    ring_count_ = 0;

    still_accum_s_         = 0.0f;
    fall_state_            = FallDetectState::IDLE;
    post_impact_elapsed_s_ = 0.0f;
    post_impact_still_s_   = 0.0f;
    prompt_remaining_s_    = 0.0f;
    prompt_dismissed_flag_ = false;
    inactivity_fired_      = false;
}

void MotionProcessor::setDisconnected(bool disconnected) {
    disconnected_ = disconnected;
}

void MotionProcessor::pushSample(float ax_g, float ay_g, float az_g,
                                 float gx_dps, float gy_dps, float gz_dps,
                                 float dt_s) {
    if (dt_s <= 0.0f) dt_s = 1.0f / cfg_.sample_rate_hz;
    ++samples_in_tick_;

    const float a_mag = std::sqrt(ax_g * ax_g + ay_g * ay_g + az_g * az_g);
    const float w_mag = std::sqrt(gx_dps * gx_dps + gy_dps * gy_dps + gz_dps * gz_dps);

    if (!g_initialized_) {
        g_est_ = a_mag;
        g_initialized_ = true;
    } else {
        const float alpha = dt_s / (cfg_.gravity_lp_tau_s + dt_s);
        g_est_ += alpha * (a_mag - g_est_);
    }

    // Dynamic acceleration a_dyn = ||a| - g_est| (works identically in 1g and microgravity)
    const float a_dyn_mg = std::fabs(a_mag - g_est_) * 1000.0f;

    adyn_ring_mg_[ring_head_]  = a_dyn_mg;
    gyro_ring_dps_[ring_head_] = w_mag;
    gyro_x_ring_dps_[ring_head_] = gx_dps;
    gyro_y_ring_dps_[ring_head_] = gy_dps;
    gyro_z_ring_dps_[ring_head_] = gz_dps;
    ring_head_ = (ring_head_ + 1) % kWindowSamples;
    if (ring_count_ < kWindowSamples) ++ring_count_;

    // Impact check (ALERT_ENGINE_SPEC.md §5: |a| >= 3.0 g)
    if (a_mag >= cfg_.impact_threshold_g) {
        impact_in_tick_ = true;
        if (fall_state_ != FallDetectState::PROMPT_COUNTDOWN) {
            fall_state_            = FallDetectState::WAIT_STILLNESS;
            post_impact_elapsed_s_ = 0.0f;
            post_impact_still_s_   = 0.0f;
        }
    }

    // Orientation estimation: complementary filter when 1g gravity present,
    // pure gyro integration when in microgravity / free-fall (HARDWARE_AUDIT.md §7.1)
    has_gravity_ref_ = (g_est_ >= cfg_.gravity_ref_min_g && g_est_ <= cfg_.gravity_ref_max_g);
    const float pitch_gyro = pitch_deg_ + gy_dps * dt_s;
    const float roll_gyro  = roll_deg_  + gx_dps * dt_s;

    if (has_gravity_ref_ && a_mag > 0.5f && a_mag < 1.5f) {
        const float accel_roll  = std::atan2(ay_g, az_g) * kRadToDeg;
        const float accel_pitch = std::atan2(-ax_g, std::sqrt(ay_g * ay_g + az_g * az_g)) * kRadToDeg;
        pitch_deg_ = wrapAngle180(0.98f * pitch_gyro + 0.02f * accel_pitch);
        roll_deg_  = wrapAngle180(0.98f * roll_gyro  + 0.02f * accel_roll);
    } else {
        pitch_deg_ = wrapAngle180(pitch_gyro);
        roll_deg_  = wrapAngle180(roll_gyro);
    }
}

bool MotionProcessor::dismissFallPrompt() {
    if (fall_state_ == FallDetectState::PROMPT_COUNTDOWN) {
        fall_state_            = FallDetectState::IDLE;
        prompt_remaining_s_    = 0.0f;
        prompt_dismissed_flag_ = true;
        return true;
    }
    return false;
}

MotionResult MotionProcessor::evaluate1Hz(float dt_s, bool monitoring, bool in_sleep_window) {
    MotionResult out{};
    const bool had_impact = impact_in_tick_;
    const uint32_t n_tick = samples_in_tick_;
    impact_in_tick_  = false;
    samples_in_tick_ = 0;

    if (prompt_dismissed_flag_) {
        out.emit_fall_prompt_dismissed = true;
        prompt_dismissed_flag_ = false;
    }

    if (disconnected_ || ring_count_ == 0 || n_tick == 0) {
        out.activity        = Activity::UNKNOWN;
        out.orientation_ref = "none";
        return out;
    }

    float sum_adyn = 0.0f;
    float sum_gyro = 0.0f;
    float sum_gx = 0.0f, sum_gy = 0.0f, sum_gz = 0.0f;
    for (size_t i = 0; i < ring_count_; ++i) {
        sum_adyn += adyn_ring_mg_[i];
        sum_gyro += gyro_ring_dps_[i];
        sum_gx += gyro_x_ring_dps_[i];
        sum_gy += gyro_y_ring_dps_[i];
        sum_gz += gyro_z_ring_dps_[i];
    }
    const float mean_adyn = sum_adyn / static_cast<float>(ring_count_);
    const float mean_gyro = sum_gyro / static_cast<float>(ring_count_);

    out.enmo_mg         = mean_adyn;
    out.gyro_dps        = mean_gyro;
    out.gyro_x_dps      = sum_gx / static_cast<float>(ring_count_);
    out.gyro_y_dps      = sum_gy / static_cast<float>(ring_count_);
    out.gyro_z_dps      = sum_gz / static_cast<float>(ring_count_);
    out.pitch_deg       = pitch_deg_;
    out.roll_deg        = roll_deg_;
    out.orientation_ref = has_gravity_ref_ ? "gravity" : "none";
    out.impact          = had_impact;

    // Activity classification (ALERT_ENGINE_SPEC.md §5)
    if (mean_adyn < cfg_.rest_enmo_max_mg && mean_gyro < cfg_.rest_gyro_max_dps) {
        out.activity = Activity::REST;
    } else if (mean_adyn < cfg_.light_enmo_max_mg) {
        out.activity = Activity::LIGHT;
    } else if (mean_adyn < cfg_.moderate_enmo_max_mg) {
        out.activity = Activity::MODERATE;
    } else {
        out.activity = Activity::VIGOROUS;
    }

    // Strict stillness check: a_dyn 2-s mean < 30 mg AND gyro < 10 dps
    const bool is_still = (mean_adyn < cfg_.still_enmo_max_mg &&
                           mean_gyro < cfg_.still_gyro_max_dps &&
                           !had_impact);
    if (is_still) {
        still_accum_s_ += dt_s;
    } else {
        still_accum_s_    = 0.0f;
        inactivity_fired_ = false;
    }
    out.still_s = static_cast<uint32_t>(still_accum_s_);

    // Fall-suspected state machine (ALERT_ENGINE_SPEC.md §5)
    switch (fall_state_) {
        case FallDetectState::IDLE:
            break;

        case FallDetectState::WAIT_STILLNESS:
            // Note: if impact occurred in THIS tick, start waiting on subsequent stillness
            if (!had_impact) {
                post_impact_elapsed_s_ += dt_s;
            }
            if (is_still) {
                fall_state_          = FallDetectState::VERIFY_STILLNESS;
                post_impact_still_s_ = dt_s;
                if (post_impact_still_s_ >= cfg_.fall_still_hold_s) {
                    fall_state_         = FallDetectState::PROMPT_COUNTDOWN;
                    prompt_remaining_s_ = cfg_.fall_prompt_countdown_s;
                }
            } else if (post_impact_elapsed_s_ > cfg_.fall_still_onset_window_s) {
                fall_state_ = FallDetectState::IDLE;
            }
            break;

        case FallDetectState::VERIFY_STILLNESS:
            if (is_still) {
                post_impact_still_s_ += dt_s;
                if (post_impact_still_s_ >= cfg_.fall_still_hold_s) {
                    fall_state_         = FallDetectState::PROMPT_COUNTDOWN;
                    prompt_remaining_s_ = cfg_.fall_prompt_countdown_s;
                }
            } else {
                // Astronaut resumed normal movement -> not incapacitated
                fall_state_ = FallDetectState::IDLE;
            }
            break;

        case FallDetectState::PROMPT_COUNTDOWN:
            prompt_remaining_s_ -= dt_s;
            if (prompt_remaining_s_ <= 0.0f) {
                prompt_remaining_s_         = 0.0f;
                fall_state_                 = FallDetectState::ALERT_TRIGGERED;
                out.emit_fall_suspected_red = true;
            }
            break;

        case FallDetectState::ALERT_TRIGGERED:
            // Return to IDLE once purposeful movement resumes so future events can arm
            if (!is_still && mean_adyn >= cfg_.rest_enmo_max_mg) {
                fall_state_ = FallDetectState::IDLE;
            }
            break;
    }

    out.fall_state      = fall_state_;
    out.fall_prompt_active = (fall_state_ == FallDetectState::PROMPT_COUNTDOWN);
    out.fall_prompt_remaining_s = out.fall_prompt_active
        ? static_cast<uint8_t>(std::ceil(prompt_remaining_s_))
        : 0;

    // 30-minute inactivity check while monitoring outside scheduled sleep window
    if (monitoring && !in_sleep_window &&
        still_accum_s_ >= cfg_.inactivity_threshold_s && !inactivity_fired_) {
        inactivity_fired_         = true;
        out.emit_inactivity_amber = true;
    }

    return out;
}

}  // namespace hw2
