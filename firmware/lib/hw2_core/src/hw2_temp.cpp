#include "hw2_temp.h"

#include <cmath>

namespace hw2 {

SkinTempProcessor::SkinTempProcessor(const SkinTempConfig& cfg) : cfg_(cfg) {
    reset();
}

void SkinTempProcessor::reset() {
    disconnected_       = false;
    has_new_sample_     = false;
    has_prev_raw_       = false;
    in_contact_         = false;
    ema_initialized_    = false;
    latest_raw_c_       = 0.0f;
    prev_raw_c_         = 0.0f;
    time_since_prev_s_  = 0.0f;
    time_since_read_s_  = 999.0f;
    contact_time_s_     = 0.0f;
    filtered_c_         = 0.0f;
}

void SkinTempProcessor::setDisconnected(bool disconnected) {
    disconnected_ = disconnected;
}

void SkinTempProcessor::pushSample(float raw_temp_c) {
    latest_raw_c_     = raw_temp_c;
    has_new_sample_   = true;
    time_since_read_s_ = 0.0f;
}

SkinTempResult SkinTempProcessor::evaluate1Hz(float dt_s) {
    SkinTempResult out{};
    out.site = "skin";

    time_since_prev_s_ += dt_s;
    if (!has_new_sample_) {
        time_since_read_s_ += dt_s;
    }

    if (disconnected_) {
        in_contact_ = false;
        contact_time_s_ = 0.0f;
        out.quality = Quality::DISCONNECTED;
        return out;
    }

    if (!has_new_sample_ && time_since_read_s_ > cfg_.stale_s) {
        out.quality = Quality::STALE;
        return out;
    }

    const float val = latest_raw_c_;
    const bool fresh = has_new_sample_;
    has_new_sample_ = false;

    // 1. Physical plausibility gate
    if (!std::isfinite(val) || val < cfg_.min_plausible_c || val > cfg_.max_plausible_c) {
        out.quality = Quality::INVALID;
        return out;
    }

    // 2. Rate-of-change plausibility gate (detects cold/hot object splash or bus glitch)
    bool rate_irregular = false;
    if (fresh && has_prev_raw_ && time_since_prev_s_ > 0.05f) {
        const float rate = std::fabs(val - prev_raw_c_) / time_since_prev_s_;
        if (rate > cfg_.max_rate_c_per_s) {
            rate_irregular = true;
        }
    }
    if (fresh) {
        prev_raw_c_        = val;
        has_prev_raw_      = true;
        time_since_prev_s_ = 0.0f;
    }

    if (rate_irregular) {
        out.temp_c  = val;
        out.quality = Quality::IRREGULAR;
        return out;
    }

    // 3. Wrist skin-contact gate with hysteresis
    const float thresh = in_contact_ ? (cfg_.contact_min_c - cfg_.contact_hyst_c) : cfg_.contact_min_c;
    if (val < thresh) {
        in_contact_      = false;
        contact_time_s_  = 0.0f;
        ema_initialized_ = false;
        out.temp_c       = val;
        out.quality      = Quality::NO_CONTACT;
        return out;
    }

    in_contact_ = true;
    if (!ema_initialized_) {
        filtered_c_      = val;
        ema_initialized_ = true;
    } else if (fresh) {
        filtered_c_ += cfg_.ema_alpha * (val - filtered_c_);
    }

    contact_time_s_ += dt_s;

    // 4. Thermal equilibrium warm-up gate (PROTOCOL.md §5: 30 s)
    if (contact_time_s_ < cfg_.warmup_s) {
        out.temp_c  = filtered_c_;
        out.quality = Quality::WARMUP;
        return out;
    }

    out.temp_c  = filtered_c_;
    out.quality = Quality::GOOD;
    return out;
}

}  // namespace hw2
