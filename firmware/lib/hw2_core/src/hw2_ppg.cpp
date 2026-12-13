#include "hw2_ppg.h"

#include <algorithm>
#include <cmath>

namespace hw2 {

namespace {
constexpr float kPi = 3.14159265358979323846f;
}  // namespace

void PpgProcessor::BiquadLP::configureButterworthLP(float fs, float fc) {
    const float ita = 1.0f / std::tan(kPi * fc / fs);
    const float q = std::sqrt(2.0f);
    b0 = 1.0f / (1.0f + q * ita + ita * ita);
    b1 = 2.0f * b0;
    b2 = b0;
    a1 = -2.0f * (ita * ita - 1.0f) * b0;
    a2 = (1.0f - q * ita + ita * ita) * b0;
    reset();
}

float PpgProcessor::BiquadLP::process(float x) {
    const float y = b0 * x + z1;
    z1 = b1 * x - a1 * y + z2;
    z2 = b2 * x - a2 * y;
    return y;
}

PpgProcessor::PpgProcessor(const PpgConfig& cfg) : cfg_(cfg) {
    reset();
}

void PpgProcessor::reset() {
    disconnected_ = false;
    samples_since_eval_ = 0;
    time_since_sample_s_ = 999.0f;
    contact_duration_s_ = 0.0f;
    total_samples_ = 0;
    saturated_count_1s_ = 0;

    dc_initialized_ = false;
    ir_dc_est_ = 0.0f;
    red_dc_est_ = 0.0f;

    // 1st-order high-pass at 0.5 Hz
    const float rc = 1.0f / (2.0f * kPi * 0.5f);
    const float dt = 1.0f / cfg_.sample_rate_hz;
    hp_alpha_ = rc / (rc + dt);
    ir_hp_prev_x_ = 0.0f;
    ir_hp_prev_y_ = 0.0f;
    red_hp_prev_x_ = 0.0f;
    red_hp_prev_y_ = 0.0f;

    ir_lp_.configureButterworthLP(cfg_.sample_rate_hz, 4.0f);
    red_lp_.configureButterworthLP(cfg_.sample_rate_hz, 4.0f);
    latest_ir_filt_ = 0.0f;

    ir_sq_blocks_.fill(0.0f);
    red_sq_blocks_.fill(0.0f);
    block_counts_.fill(0);
    block_idx_ = 0;
    cur_ir_sq_sum_ = 0.0f;
    cur_red_sq_sum_ = 0.0f;
    cur_sq_count_ = 0;
    ir_peak_1s_ = -1e9f;
    ir_trough_1s_ = 1e9f;

    prev2_ir_ = 0.0f;
    prev1_ir_ = 0.0f;
    env_peak_ = 20.0f;
    last_peak_idx_ = 0;
    has_last_peak_ = false;

    ibis_s_.fill(0.0f);
    ibi_sample_stamp_.fill(0);
    ibi_count_ = 0;
    ibi_head_ = 0;
}

void PpgProcessor::setDisconnected(bool disconnected) {
    disconnected_ = disconnected;
}

void PpgProcessor::pushSample(uint32_t red_raw, uint32_t ir_raw) {
    ++total_samples_;
    ++samples_since_eval_;
    time_since_sample_s_ = 0.0f;

    if (red_raw >= cfg_.adc_saturation || ir_raw >= cfg_.adc_saturation) {
        ++saturated_count_1s_;
    }

    const float ir_f  = static_cast<float>(ir_raw);
    const float red_f = static_cast<float>(red_raw);

    if (!dc_initialized_) {
        ir_dc_est_     = ir_f;
        red_dc_est_    = red_f;
        ir_hp_prev_x_  = ir_f;
        red_hp_prev_x_ = red_f;
        dc_initialized_ = true;
    } else {
        // Smooth DC tracker (~0.8 s time constant at 100 Hz)
        constexpr float kDcAlpha = 0.015f;
        ir_dc_est_  += kDcAlpha * (ir_f - ir_dc_est_);
        red_dc_est_ += kDcAlpha * (red_f - red_dc_est_);
    }

    // Keep processing even weak/off-wrist samples. Quality is labeled later;
    // retaining them lets diagnostics and signal-learning see the full range.
    // High-pass 0.5 Hz -> Low-pass 4.0 Hz bandpass
    const float ir_hp  = hp_alpha_ * (ir_hp_prev_y_ + ir_f - ir_hp_prev_x_);
    ir_hp_prev_x_      = ir_f;
    ir_hp_prev_y_      = ir_hp;

    const float red_hp = hp_alpha_ * (red_hp_prev_y_ + red_f - red_hp_prev_x_);
    red_hp_prev_x_     = red_f;
    red_hp_prev_y_     = red_hp;

    // Invert AC polarity so systolic blood volume pulse is a positive peak
    const float ir_bp  = -ir_lp_.process(ir_hp);
    const float red_bp = -red_lp_.process(red_hp);
    latest_ir_filt_    = ir_bp;

    cur_ir_sq_sum_  += ir_bp * ir_bp;
    cur_red_sq_sum_ += red_bp * red_bp;
    ++cur_sq_count_;

    if (ir_bp > ir_peak_1s_)   ir_peak_1s_   = ir_bp;
    if (ir_bp < ir_trough_1s_) ir_trough_1s_ = ir_bp;

    // Adaptive systolic peak detection on filtered IR signal
    env_peak_ *= 0.9965f;  // gentle envelope decay (~2.8 s half-life at 100 Hz)
    if (env_peak_ < 8.0f) env_peak_ = 8.0f;

    const uint32_t min_refractory = static_cast<uint32_t>(0.26f * cfg_.sample_rate_hz);  // ~230 bpm max
    const uint32_t max_interval   = static_cast<uint32_t>(2.10f * cfg_.sample_rate_hz);  // ~28.5 bpm min

    // Local maximum at prev1_ir_ (1 sample ago)
    const float adaptive_thresh = 0.38f * env_peak_;
    if (prev1_ir_ > prev2_ir_ && prev1_ir_ >= ir_bp && prev1_ir_ > adaptive_thresh) {
        const uint32_t peak_idx = total_samples_ - 1;
        if (!has_last_peak_) {
            has_last_peak_ = true;
            last_peak_idx_ = peak_idx;
            env_peak_ = std::max(env_peak_, prev1_ir_);
        } else {
            const uint32_t delta_samples = peak_idx - last_peak_idx_;
            if (delta_samples >= min_refractory) {
                env_peak_ = 0.7f * env_peak_ + 0.3f * prev1_ir_;
                if (delta_samples <= max_interval) {
                    const float ibi = static_cast<float>(delta_samples) / cfg_.sample_rate_hz;
                    ibis_s_[ibi_head_] = ibi;
                    ibi_sample_stamp_[ibi_head_] = peak_idx;
                    ibi_head_ = (ibi_head_ + 1) % kMaxIbis;
                    if (ibi_count_ < kMaxIbis) ++ibi_count_;
                }
                last_peak_idx_ = peak_idx;
            } else if (prev1_ir_ > env_peak_) {
                // Higher true peak arrived right after tiny early inflection
                env_peak_ = prev1_ir_;
            }
        }
    }

    prev2_ir_ = prev1_ir_;
    prev1_ir_ = ir_bp;
}

PpgResult PpgProcessor::evaluate1Hz(float dt_s, float enmo_mg, float gyro_dps) {
    PpgResult out{};
    out.spo2_calibrated = false;
    out.ir_dc  = ir_dc_est_;
    out.red_dc = red_dc_est_;
    out.latest_filtered_ir = latest_ir_filt_;

    if (samples_since_eval_ == 0) {
        time_since_sample_s_ += dt_s;
    }
    const uint32_t n_new = samples_since_eval_;
    const uint32_t sat_1s = saturated_count_1s_;
    samples_since_eval_ = 0;
    saturated_count_1s_ = 0;

    // Roll 1-second RMS block into 4-second ring
    if (cur_sq_count_ > 0) {
        ir_sq_blocks_[block_idx_]  = cur_ir_sq_sum_;
        red_sq_blocks_[block_idx_] = cur_red_sq_sum_;
        block_counts_[block_idx_]  = cur_sq_count_;
        block_idx_ = (block_idx_ + 1) % kRmsBlocks;
    }
    cur_ir_sq_sum_ = 0.0f;
    cur_red_sq_sum_ = 0.0f;
    cur_sq_count_ = 0;

    const float p2p_1s = (ir_peak_1s_ > ir_trough_1s_) ? (ir_peak_1s_ - ir_trough_1s_) : 0.0f;
    ir_peak_1s_   = -1e9f;
    ir_trough_1s_ = 1e9f;

    // 1. Disconnected check
    if (disconnected_) {
        contact_duration_s_ = 0.0f;
        out.hr_quality   = Quality::DISCONNECTED;
        out.spo2_quality = Quality::DISCONNECTED;
        return out;
    }

    // 2. Stale check
    if (n_new == 0 && time_since_sample_s_ > cfg_.stale_s) {
        contact_duration_s_ = 0.0f;
        out.hr_quality   = Quality::STALE;
        out.spo2_quality = Quality::STALE;
        return out;
    }

    // 3. ADC saturation check (>10% of samples in 1s window railed)
    if (n_new > 0 && sat_1s * 10 >= n_new) {
        out.hr_quality   = Quality::SATURATED;
        out.spo2_quality = Quality::SATURATED;
        return out;
    }

    // Contact and signal quality label estimates; never discard the raw signal.
    const bool has_contact = dc_initialized_ && ir_dc_est_ >= cfg_.ir_dc_contact_min;

    // Compute 4-second AC RMS and Perfusion Index
    float sum_ir_sq = 0.0f;
    float sum_red_sq = 0.0f;
    uint32_t sum_cnt = 0;
    for (size_t i = 0; i < kRmsBlocks; ++i) {
        sum_ir_sq  += ir_sq_blocks_[i];
        sum_red_sq += red_sq_blocks_[i];
        sum_cnt    += block_counts_[i];
    }
    const float ir_ac_rms  = (sum_cnt > 0) ? std::sqrt(sum_ir_sq / static_cast<float>(sum_cnt)) : 0.0f;
    const float red_ac_rms = (sum_cnt > 0) ? std::sqrt(sum_red_sq / static_cast<float>(sum_cnt)) : 0.0f;

    // Perfusion index (%): peak-to-peak approx = 2*sqrt(2)*RMS for quasi-sinusoidal PPG
    const float ac_pp_est = std::max(p2p_1s, 2.8284f * ir_ac_rms);
    out.pi_pct = (ir_dc_est_ > 1.0f) ? (100.0f * ac_pp_est / ir_dc_est_) : 0.0f;

    if (has_contact) contact_duration_s_ += dt_s;
    else contact_duration_s_ = 0.0f;
    const bool warming_up = has_contact && contact_duration_s_ < cfg_.warmup_s;
    const bool low_perfusion = out.pi_pct < cfg_.pi_min_pct;

    // Collect recent IBIs within the last 6 seconds
    const uint32_t recency_window = static_cast<uint32_t>(6.0f * cfg_.sample_rate_hz);
    std::array<float, kMaxIbis> valid_ibis{};
    size_t n_valid_ibis = 0;
    for (size_t i = 0; i < ibi_count_; ++i) {
        if (total_samples_ - ibi_sample_stamp_[i] <= recency_window) {
            valid_ibis[n_valid_ibis++] = ibis_s_[i];
        }
    }

    // Compute IBI median & coefficient of variation
    float ibi_cv = 1.0f;
    float hr_est = 0.0f;
    if (n_valid_ibis >= 2) {
        std::array<float, kMaxIbis> sorted = valid_ibis;
        std::sort(sorted.begin(), sorted.begin() + n_valid_ibis);
        const float median_ibi = (n_valid_ibis % 2 == 1)
            ? sorted[n_valid_ibis / 2]
            : 0.5f * (sorted[n_valid_ibis / 2 - 1] + sorted[n_valid_ibis / 2]);

        float mean_ibi = 0.0f;
        for (size_t i = 0; i < n_valid_ibis; ++i) mean_ibi += valid_ibis[i];
        mean_ibi /= static_cast<float>(n_valid_ibis);

        float var_ibi = 0.0f;
        for (size_t i = 0; i < n_valid_ibis; ++i) {
            const float d = valid_ibis[i] - mean_ibi;
            var_ibi += d * d;
        }
        var_ibi /= static_cast<float>(n_valid_ibis);
        ibi_cv = (mean_ibi > 1e-3f) ? (std::sqrt(var_ibi) / mean_ibi) : 1.0f;
        hr_est = (median_ibi > 1e-3f) ? (60.0f / median_ibi) : 0.0f;
        out.hr_bpm = hr_est;
    }

    // 7. Motion artefact gate: vigorous movement OR moderate movement + PPG beat instability
    const bool high_motion = (enmo_mg >= cfg_.motion_vigorous_mg) ||
                             ((enmo_mg >= cfg_.motion_enmo_gate_mg || gyro_dps >= cfg_.motion_gyro_gate_dps) &&
                              (n_valid_ibis < 2 || ibi_cv > 0.12f));
    if (high_motion) {
        out.hr_quality   = Quality::MOTION;
        out.spo2_quality = Quality::MOTION;
    // 8. Beat-interval consistency & HR plausibility
    } else if (n_valid_ibis < 2 || ibi_cv > cfg_.ibi_max_cv) {
        out.hr_quality   = Quality::IRREGULAR;
        out.spo2_quality = Quality::IRREGULAR;
    } else {
        out.hr_quality = (hr_est < cfg_.hr_min_bpm || hr_est > cfg_.hr_max_bpm)
                             ? Quality::INVALID : Quality::GOOD;
    }

    // 9. Ratio-of-Ratios SpO2 estimation (Maxim AN6845 generic curve, flagged calibrated=false)
    if (red_dc_est_ > 1000.0f && ir_dc_est_ > 1.0f && ir_ac_rms > 1.0f && red_ac_rms > 0.5f) {
        const float r_red = red_ac_rms / red_dc_est_;
        const float r_ir  = ir_ac_rms / ir_dc_est_;
        const float ratio = r_red / r_ir;

        if (ratio < 0.20f || ratio > 2.20f) {
            out.spo2_quality = Quality::INVALID;
        } else {
            float spo2 = -45.060f * ratio * ratio + 30.354f * ratio + 94.845f;
            if (spo2 > 100.0f && spo2 <= 101.5f) {
                spo2 = 100.0f;  // Clamp slight polynomial overshoot around R ~ 0.34
            }
            if (spo2 < cfg_.spo2_min_pct || spo2 > cfg_.spo2_max_pct) {
                out.spo2_pct     = spo2;
                out.spo2_quality = Quality::INVALID;
            } else {
                out.spo2_pct     = spo2;
                out.spo2_quality = (out.hr_quality == Quality::GOOD) ? Quality::GOOD : out.hr_quality;
            }
        }
    } else {
        out.spo2_quality = Quality::LOW_PERFUSION;
    }

    // Estimates remain available during warm-up, weak perfusion, movement,
    // and no-contact states; the quality label prevents these from training a
    // personal baseline or raising clinical alerts as if they were reliable.
    if (!has_contact) {
        out.hr_bpm       = std::nullopt;
        out.spo2_pct     = std::nullopt;
        out.hr_quality   = Quality::NO_CONTACT;
        out.spo2_quality = Quality::NO_CONTACT;
    } else if (warming_up) {
        if (out.hr_quality != Quality::INVALID) out.hr_quality = Quality::WARMUP;
        if (out.spo2_quality != Quality::INVALID) out.spo2_quality = Quality::WARMUP;
    } else if (low_perfusion) {
        if (out.hr_quality != Quality::INVALID) out.hr_quality = Quality::LOW_PERFUSION;
        if (out.spo2_quality != Quality::INVALID) out.spo2_quality = Quality::LOW_PERFUSION;
    }
    return out;
}

}  // namespace hw2
