#pragma once

#include <array>
#include <cstdint>
#include "hw2_types.h"

namespace hw2 {

// Normative Motion, Microgravity-Safe Activity, Fall-Suspected & Inactivity Engine
// Implements ALERT_ENGINE_SPEC.md §5 and HARDWARE_AUDIT.md §7.1
struct MotionConfig {
    float sample_rate_hz            = 50.0f;
    float gravity_lp_tau_s          = 2.0f;     // 1st-order LPF tau = 2 s for g_est
    float rest_enmo_max_mg          = 30.0f;    // REST < 30 mg AND gyro < 20 dps
    float rest_gyro_max_dps         = 20.0f;
    float light_enmo_max_mg         = 100.0f;   // LIGHT < 100 mg
    float moderate_enmo_max_mg      = 300.0f;   // MODERATE < 300 mg, VIGOROUS >= 300 mg
    float impact_threshold_g        = 3.0f;     // |a| >= 3.0 g
    float still_enmo_max_mg         = 30.0f;    // Stillness: a_dyn 2-s mean < 30 mg
    float still_gyro_max_dps        = 10.0f;    // Stillness: gyro 2-s mean < 10 dps
    float fall_still_onset_window_s = 2.0f;     // Impact followed within 2 s by stillness
    float fall_still_hold_s         = 20.0f;    // Stillness lasting >= 20 s -> prompt
    float fall_prompt_countdown_s   = 30.0f;    // "ARE YOU OK?" 30 s countdown
    float inactivity_threshold_s    = 1800.0f;  // 30 min stillness while monitoring
    float gravity_ref_min_g         = 0.75f;    // Gravity reference valid band [0.75g, 1.25g]
    float gravity_ref_max_g         = 1.25f;
};

enum class FallDetectState : uint8_t {
    IDLE = 0,
    WAIT_STILLNESS,     // Within 2 s post-impact waiting for stillness onset
    VERIFY_STILLNESS,   // Counting up to 20 s of continuous stillness
    PROMPT_COUNTDOWN,   // Showing "ARE YOU OK?" 30 s countdown
    ALERT_TRIGGERED     // RED fall_suspected emitted
};

struct MotionResult {
    Activity activity           = Activity::UNKNOWN;
    float enmo_mg               = 0.0f;
    float gyro_dps              = 0.0f;
    float gyro_x_dps            = 0.0f;
    float gyro_y_dps            = 0.0f;
    float gyro_z_dps            = 0.0f;
    float pitch_deg             = 0.0f;
    float roll_deg              = 0.0f;
    const char* orientation_ref = "none";  // "gravity" | "none" (microgravity safe)
    bool impact                 = false;
    uint32_t still_s            = 0;

    // Fall-suspected & inactivity status
    FallDetectState fall_state      = FallDetectState::IDLE;
    bool fall_prompt_active         = false;
    uint8_t fall_prompt_remaining_s = 0;
    bool emit_fall_suspected_red    = false;  // Fires once when 30 s prompt expires
    bool emit_fall_prompt_dismissed = false;  // Audit flag when user cancels prompt
    bool emit_inactivity_amber      = false;  // Fires once at 30 min stillness
};

class MotionProcessor {
public:
    explicit MotionProcessor(const MotionConfig& cfg = MotionConfig{});

    void reset();
    void setDisconnected(bool disconnected);

    // Push 6-axis IMU sample: accel in g, gyro in deg/s
    void pushSample(float ax_g, float ay_g, float az_g,
                    float gx_dps, float gy_dps, float gz_dps,
                    float dt_s = 0.02f);

    // Dismiss active "ARE YOU OK?" prompt via touch or button press
    bool dismissFallPrompt();

    // Evaluate 1 Hz motion summary and fall/inactivity rules
    MotionResult evaluate1Hz(float dt_s, bool monitoring, bool in_sleep_window = false);

private:
    MotionConfig cfg_;
    bool disconnected_       = false;
    bool g_initialized_      = false;
    float g_est_             = 1.0f;
    float pitch_deg_         = 0.0f;
    float roll_deg_          = 0.0f;
    bool has_gravity_ref_    = false;
    bool impact_in_tick_     = false;
    uint32_t samples_in_tick_ = 0;

    // 2-second sliding buffer (100 samples at 50 Hz)
    static constexpr size_t kWindowSamples = 100;
    std::array<float, kWindowSamples> adyn_ring_mg_{};
    std::array<float, kWindowSamples> gyro_ring_dps_{};
    std::array<float, kWindowSamples> gyro_x_ring_dps_{};
    std::array<float, kWindowSamples> gyro_y_ring_dps_{};
    std::array<float, kWindowSamples> gyro_z_ring_dps_{};
    size_t ring_head_  = 0;
    size_t ring_count_ = 0;

    // Stillness, fall-suspected, and inactivity state
    float still_accum_s_         = 0.0f;
    FallDetectState fall_state_  = FallDetectState::IDLE;
    float post_impact_elapsed_s_ = 0.0f;
    float post_impact_still_s_   = 0.0f;
    float prompt_remaining_s_    = 0.0f;
    bool prompt_dismissed_flag_  = false;
    bool inactivity_fired_       = false;
};

}  // namespace hw2
