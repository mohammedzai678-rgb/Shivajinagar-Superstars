#pragma once

#include <optional>
#include "hw2_types.h"

namespace hw2 {

// Wrist skin temperature signal processor (MAX30205)
// Explicitly represents WRIST SKIN temperature (site="skin"), NOT core temperature.
struct SkinTempConfig {
    float warmup_s           = 30.0f;  // PROTOCOL.md §5: temp 30 s warm-up
    float stale_s            = 10.0f;  // PROTOCOL.md §5: 10 s sensor freshness window
    float min_plausible_c    = 15.0f;  // Below -> INVALID
    float max_plausible_c    = 45.0f;  // Above -> INVALID
    float contact_min_c      = 26.5f;  // Tuned to recorded worn readings near 27 C; ambient remains quality-labeled
    float contact_hyst_c     = 0.3f;   // Hysteresis on wrist contact exit
    float max_rate_c_per_s   = 0.50f;  // Exceeding -> IRREGULAR (thermal transient artefact)
    float ema_alpha          = 0.35f;  // Light 1 Hz smoothing on valid readings
};

struct SkinTempResult {
    std::optional<float> temp_c;
    Quality quality = Quality::DISCONNECTED;
    const char* site = "skin";
};

class SkinTempProcessor {
public:
    explicit SkinTempProcessor(const SkinTempConfig& cfg = SkinTempConfig{});

    void reset();
    void setDisconnected(bool disconnected);

    // Push a raw temperature sample in degrees Celsius
    void pushSample(float raw_temp_c);

    // Evaluate 1 Hz output
    SkinTempResult evaluate1Hz(float dt_s);

private:
    SkinTempConfig cfg_;
    bool disconnected_       = false;
    bool has_new_sample_     = false;
    bool has_prev_raw_       = false;
    bool in_contact_         = false;
    bool ema_initialized_    = false;
    float latest_raw_c_      = 0.0f;
    float prev_raw_c_        = 0.0f;
    float time_since_prev_s_ = 0.0f;
    float time_since_read_s_ = 999.0f;
    float contact_time_s_    = 0.0f;
    float filtered_c_        = 0.0f;
};

}  // namespace hw2
