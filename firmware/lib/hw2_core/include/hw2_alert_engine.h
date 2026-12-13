#pragma once

#include <array>
#include <cstdint>
#include <optional>
#include <string>
#include <vector>
#include "hw2_types.h"

namespace hw2 {

struct MetricParams {
    bool two_sided       = true;   // true: |z|, false: max(0, -z) (low-only)
    double scale_floor   = 3.0;
    double z_amber       = 3.0;
    double z_red         = 5.0;
    double hyst          = 0.5;
    double T_amber       = 60.0;
    double T_red         = 20.0;
    double T_escalate    = 600.0;
    double T_clear       = 60.0;
    double T_stale       = 10.0;
    double T_unrel_reset = 30.0;
    double T_degraded    = 120.0;
};

struct SafetyNetLimits {
    // HR
    double hr_red_low      = 40.0;
    double hr_red_high     = 180.0;
    double hr_amber_low    = 45.0;
    double hr_amber_high   = 150.0;
    // SpO2
    double spo2_red_low    = 88.0;
    double spo2_amber_low  = 92.0;
    // Skin Temp
    double temp_amber_high = 37.5;
    double temp_red_high   = 39.0;
};

struct BaselineGroupStats {
    double center = 0.0;
    double scale  = 1.0;
    uint32_t n    = 0;
};

struct MetricBaseline {
    std::optional<BaselineGroupStats> rest;
    std::optional<BaselineGroupStats> light;
    std::optional<BaselineGroupStats> active;

    std::optional<BaselineGroupStats> forActivity(Activity a) const {
        switch (a) {
            case Activity::REST:     return rest;
            case Activity::LIGHT:    return light;
            case Activity::MODERATE:
            case Activity::VIGOROUS: return active;
            case Activity::UNKNOWN:  return rest;
        }
        return rest;
    }
};

struct PersonalBaseline {
    uint32_t version    = 0;
    std::string status  = "learning";
    double confidence   = 0.0;
    MetricBaseline hr;
    MetricBaseline spo2;
    MetricBaseline temp;
};

struct MetricTickInput {
    std::optional<double> value;
    Quality quality      = Quality::DISCONNECTED;
    bool is_fresh_sample = true;  // Set false if re-feeding a cached old reading
};

struct AlertTickInput {
    int64_t t_s       = 0;        // Monotonic tick time in seconds (0, 1, 2, ...)
    int64_t epoch_s   = 0;        // Wall-clock UTC epoch seconds for ID generation
    double dt_s       = 1.0;      // Step duration (default 1.0 s)
    bool monitoring   = true;
    Activity activity = Activity::REST;
    MetricTickInput hr;
    MetricTickInput spo2;
    MetricTickInput temp;
};

struct AlertEvent {
    int64_t t_s               = 0;
    std::string alert_id;
    AlertKind kind            = AlertKind::RAISED;
    MetricId metric           = MetricId::HR;
    AlertLevel level          = AlertLevel::AMBER;
    AlertLevel previous_level = AlertLevel::GREEN;
    std::optional<double> value;
    std::optional<double> z;
    bool has_baseline         = false;
    BaselineGroupStats baseline_used{};
    uint32_t baseline_version = 0;
    std::string activity_group;
    Activity activity         = Activity::REST;
    Quality quality           = Quality::GOOD;
    std::string rule;
    std::string reason;
    int64_t started_at_t_s    = 0;
    int64_t started_epoch_s   = 0;
};

struct MetricEvalOutput {
    AlertLevel state      = AlertLevel::UNRELIABLE;  // Current output_state
    AlertLevel level      = AlertLevel::GREEN;       // Underlying alert FSM level
    AlertLevel held_level = AlertLevel::GREEN;       // Last reliable level for UI display
    Quality reason_q      = Quality::DISCONNECTED;   // Quality or STALE when UNRELIABLE
    std::optional<double> z;
    bool degraded_active  = false;
};

struct AlertTickOutput {
    MetricEvalOutput hr;
    MetricEvalOutput spo2;
    MetricEvalOutput temp;
    AlertLevel overall = AlertLevel::GREEN;
    std::vector<AlertEvent> events;
};

class AlertEngine {
public:
    AlertEngine();

    void reset();

    void setDeviceId(std::string device_id) { device_id_ = std::move(device_id); }
    void setSafetyNet(const SafetyNetLimits& limits) { safety_net_ = limits; }
    void setBaseline(const PersonalBaseline& baseline) { baseline_ = baseline; }
    void setMetricParams(MetricId m, const MetricParams& p);

    const SafetyNetLimits& safetyNet() const { return safety_net_; }
    const PersonalBaseline& baseline() const { return baseline_; }
    const MetricParams& metricParams(MetricId m) const;

    // Evaluates one 1-second tick across HR, SpO2, Temp in normative order
    AlertTickOutput tick(const AlertTickInput& in, uint16_t rand_seed = 0);

    // Injects or clears external system alert levels (e.g. RED fall_suspected) into overall calculation
    void setExternalSystemAlert(AlertLevel lvl) { external_sys_level_ = lvl; }

private:
    struct MetricState {
        AlertLevel level        = AlertLevel::GREEN;
        AlertLevel held_level   = AlertLevel::GREEN;
        AlertLevel output_state = AlertLevel::GREEN;
        Quality last_reason_q   = Quality::GOOD;
        std::optional<double> last_z;

        bool has_valid_ever     = false;
        double t_last_valid     = -1e9;
        double unrel_time       = 0.0;
        double amber_t          = 0.0;
        double red_t            = 0.0;
        double in_amber_t       = 0.0;
        double clear_t          = 0.0;

        std::string active_alert_id;
        std::string active_rule;
        int64_t episode_start_t_s     = 0;
        int64_t episode_start_epoch_s = 0;

        bool degraded_raised          = false;
        std::string degraded_alert_id;
        int64_t degraded_start_t_s     = 0;
        int64_t degraded_start_epoch_s = 0;
    };

    AlertLevel evaluateSafetyNet(size_t idx, double x) const;
    std::string makeAlertId(MetricId m, int64_t epoch_s, int64_t t_s, uint16_t rand_seed);

    std::string device_id_ = "HW2-000000000000";
    std::array<MetricParams, 3> params_{};
    SafetyNetLimits safety_net_{};
    PersonalBaseline baseline_{};

    std::array<MetricState, 3> states_{};
    std::array<AlertLevel, 3> prev_cand_{AlertLevel::GREEN, AlertLevel::GREEN, AlertLevel::GREEN};
    AlertLevel external_sys_level_ = AlertLevel::GREEN;
    uint32_t id_counter_ = 0;
};

}  // namespace hw2
