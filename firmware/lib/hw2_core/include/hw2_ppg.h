#pragma once

#include <array>
#include <cstdint>
#include <optional>
#include "hw2_types.h"

namespace hw2 {

struct PpgConfig {
    float sample_rate_hz       = 100.0f;
    float warmup_s             = 8.0f;       // PROTOCOL.md §5: PPG 8 s warm-up
    float stale_s              = 10.0f;      // PROTOCOL.md §5: 10 s freshness window
    uint32_t adc_saturation    = 255000;     // MAX30102 18-bit full scale = 262143
    float ir_dc_contact_min    = 12000.0f;   // Calibrated between observed off-wrist (~8k) and worn (~38k) signal
    float pi_min_pct           = 0.12f;      // Minimum Perfusion Index (%)
    float hr_min_bpm           = 30.0f;      // Plausibility lower bound
    float hr_max_bpm           = 220.0f;     // Plausibility upper bound
    float spo2_min_pct         = 70.0f;      // Plausibility lower bound
    float spo2_max_pct         = 100.0f;     // Plausibility upper bound
    float ibi_max_cv           = 0.24f;      // Maximum beat-interval CV for GOOD quality
    float motion_enmo_gate_mg  = 85.0f;      // Accel ENMO threshold for motion artefact
    float motion_vigorous_mg   = 180.0f;     // High dynamic accel forces MOTION quality
    float motion_gyro_gate_dps = 50.0f;      // Gyro rate threshold for motion artefact
};

struct PpgResult {
    std::optional<float> hr_bpm;
    Quality hr_quality = Quality::DISCONNECTED;

    std::optional<float> spo2_pct;
    Quality spo2_quality = Quality::DISCONNECTED;
    bool spo2_calibrated = false;  // Always false until clinical reference calibration

    float pi_pct = 0.0f;
    float ir_dc  = 0.0f;
    float red_dc = 0.0f;
    float latest_filtered_ir = 0.0f;  // For live UI waveform trace
};

class PpgProcessor {
public:
    explicit PpgProcessor(const PpgConfig& cfg = PpgConfig{});

    void reset();
    void setDisconnected(bool disconnected);

    // Feed single synchronized Red + IR sample at sample_rate_hz (100 Hz default)
    void pushSample(uint32_t red_raw, uint32_t ir_raw);

    // Evaluate 1 Hz summary output given current motion metrics and elapsed time
    PpgResult evaluate1Hz(float dt_s, float enmo_mg, float gyro_dps);

    const PpgConfig& config() const { return cfg_; }

private:
    struct BiquadLP {
        float b0 = 0.0f, b1 = 0.0f, b2 = 0.0f;
        float a1 = 0.0f, a2 = 0.0f;
        float z1 = 0.0f, z2 = 0.0f;

        void configureButterworthLP(float fs, float fc);
        void reset() { z1 = 0.0f; z2 = 0.0f; }
        float process(float x);
    };

    PpgConfig cfg_;
    bool disconnected_ = false;

    // Sample counters and freshness
    uint32_t samples_since_eval_ = 0;
    float time_since_sample_s_   = 999.0f;
    float contact_duration_s_    = 0.0f;
    uint32_t total_samples_      = 0;

    // Saturation counter within current 1s window
    uint32_t saturated_count_1s_ = 0;

    // DC removal + bandpass state (0.5 Hz HP + 4.0 Hz 2nd-order Butterworth LP)
    bool dc_initialized_ = false;
    float ir_dc_est_     = 0.0f;
    float red_dc_est_    = 0.0f;
    float hp_alpha_      = 0.969f;
    float ir_hp_prev_x_  = 0.0f;
    float ir_hp_prev_y_  = 0.0f;
    float red_hp_prev_x_ = 0.0f;
    float red_hp_prev_y_ = 0.0f;
    BiquadLP ir_lp_;
    BiquadLP red_lp_;
    float latest_ir_filt_ = 0.0f;

    // Sliding 4-second AC RMS accumulators (4 blocks of 1 second)
    static constexpr size_t kRmsBlocks = 4;
    std::array<float, kRmsBlocks> ir_sq_blocks_{};
    std::array<float, kRmsBlocks> red_sq_blocks_{};
    std::array<uint32_t, kRmsBlocks> block_counts_{};
    size_t block_idx_ = 0;
    float cur_ir_sq_sum_   = 0.0f;
    float cur_red_sq_sum_  = 0.0f;
    uint32_t cur_sq_count_ = 0;
    float ir_peak_1s_      = 0.0f;
    float ir_trough_1s_    = 0.0f;

    // Adaptive peak detector on filtered IR signal (inverted absorption -> pulse peak)
    float prev2_ir_          = 0.0f;
    float prev1_ir_          = 0.0f;
    float env_peak_          = 20.0f;
    uint32_t last_peak_idx_  = 0;
    bool has_last_peak_      = false;

    static constexpr size_t kMaxIbis = 8;
    std::array<float, kMaxIbis> ibis_s_{};
    std::array<uint32_t, kMaxIbis> ibi_sample_stamp_{};
    size_t ibi_count_ = 0;
    size_t ibi_head_  = 0;
};

}  // namespace hw2
