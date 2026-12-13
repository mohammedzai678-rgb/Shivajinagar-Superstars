#include "hw2_alert_engine.h"
#include "hw2_protocol_ids.h"

#include <algorithm>
#include <cmath>
#include <cstdio>

namespace hw2 {

namespace {

constexpr size_t kIdxHr   = 0;
constexpr size_t kIdxSpo2 = 1;
constexpr size_t kIdxTemp = 2;

MetricId idxToMetric(size_t idx) {
    if (idx == kIdxHr)   return MetricId::HR;
    if (idx == kIdxSpo2) return MetricId::SPO2;
    return MetricId::TEMP;
}

const char* metricDisplayUnit(size_t idx) {
    if (idx == kIdxHr)   return "bpm";
    if (idx == kIdxSpo2) return "%";
    return "C";
}

AlertLevel maxAlertLevel(AlertLevel a, AlertLevel b) {
    // Only used for GREEN(0), AMBER(1), RED(2)
    return (static_cast<uint8_t>(a) >= static_cast<uint8_t>(b)) ? a : b;
}

}  // namespace

AlertEngine::AlertEngine() {
    // Normative defaults from protocol/ALERT_ENGINE_SPEC.md §2
    MetricParams hr{};
    hr.two_sided     = true;
    hr.scale_floor   = 3.0;
    hr.z_amber       = 3.0;
    hr.z_red         = 5.0;
    hr.hyst          = 0.5;
    hr.T_amber       = 60.0;
    hr.T_red         = 20.0;
    hr.T_escalate    = 600.0;
    hr.T_clear       = 60.0;
    hr.T_stale       = 10.0;
    hr.T_unrel_reset = 30.0;
    hr.T_degraded    = 120.0;

    MetricParams spo2{};
    spo2.two_sided     = false;  // low-only
    spo2.scale_floor   = 1.0;
    spo2.z_amber       = 3.0;
    spo2.z_red         = 5.0;
    spo2.hyst          = 0.5;
    spo2.T_amber       = 60.0;
    spo2.T_red         = 20.0;
    spo2.T_escalate    = 600.0;
    spo2.T_clear       = 60.0;
    spo2.T_stale       = 10.0;
    spo2.T_unrel_reset = 30.0;
    spo2.T_degraded    = 120.0;

    MetricParams temp{};
    temp.two_sided     = true;
    temp.scale_floor   = 0.20;
    temp.z_amber       = 3.0;
    temp.z_red         = 5.0;
    temp.hyst          = 0.5;
    temp.T_amber       = 120.0;
    temp.T_red         = 60.0;
    temp.T_escalate    = 1800.0;
    temp.T_clear       = 120.0;
    temp.T_stale       = 30.0;
    temp.T_unrel_reset = 60.0;
    temp.T_degraded    = 300.0;

    params_[kIdxHr]   = hr;
    params_[kIdxSpo2] = spo2;
    params_[kIdxTemp] = temp;

    reset();
}

void AlertEngine::reset() {
    for (auto& st : states_) {
        st = MetricState{};
    }
    prev_cand_ = {AlertLevel::GREEN, AlertLevel::GREEN, AlertLevel::GREEN};
    external_sys_level_ = AlertLevel::GREEN;
    id_counter_ = 0;
}

void AlertEngine::setMetricParams(MetricId m, const MetricParams& p) {
    if (m == MetricId::HR)        params_[kIdxHr]   = p;
    else if (m == MetricId::SPO2) params_[kIdxSpo2] = p;
    else if (m == MetricId::TEMP) params_[kIdxTemp] = p;
}

const MetricParams& AlertEngine::metricParams(MetricId m) const {
    if (m == MetricId::SPO2) return params_[kIdxSpo2];
    if (m == MetricId::TEMP) return params_[kIdxTemp];
    return params_[kIdxHr];
}

AlertLevel AlertEngine::evaluateSafetyNet(size_t idx, double x) const {
    if (idx == kIdxHr) {
        if (x < safety_net_.hr_red_low || x > safety_net_.hr_red_high)     return AlertLevel::RED;
        if (x < safety_net_.hr_amber_low || x > safety_net_.hr_amber_high) return AlertLevel::AMBER;
        return AlertLevel::GREEN;
    }
    if (idx == kIdxSpo2) {
        if (x < safety_net_.spo2_red_low)   return AlertLevel::RED;
        if (x < safety_net_.spo2_amber_low) return AlertLevel::AMBER;
        return AlertLevel::GREEN;
    }
    // Skin Temp
    if (x > safety_net_.temp_red_high)   return AlertLevel::RED;
    if (x > safety_net_.temp_amber_high) return AlertLevel::AMBER;
    return AlertLevel::GREEN;
}

std::string AlertEngine::makeAlertId(MetricId m, int64_t epoch_s, int64_t t_s, uint16_t rand_seed) {
    ++id_counter_;
    const uint16_t h = static_cast<uint16_t>((rand_seed ^ (id_counter_ * 0x9E37U) ^ static_cast<uint16_t>(t_s)) & 0xFFFFU);
    const int64_t ts = (epoch_s > 0) ? epoch_s : t_s;
    return formatAlertId(device_id_, ts, m, h);
}

AlertTickOutput AlertEngine::tick(const AlertTickInput& in, uint16_t rand_seed) {
    AlertTickOutput out{};
    const double t_now = static_cast<double>(in.t_s);
    const double dt    = (in.dt_s > 0.0) ? in.dt_s : 1.0;

    const std::array<MetricTickInput, 3> inputs = {in.hr, in.spo2, in.temp};
    const std::array<const MetricBaseline*, 3> metric_baselines = {
        &baseline_.hr, &baseline_.spo2, &baseline_.temp
    };
    std::array<AlertLevel, 3> this_cand = {AlertLevel::GREEN, AlertLevel::GREEN, AlertLevel::GREEN};

    // Process metrics in normative order: hr, spo2, temp (ALERT_ENGINE_SPEC.md §3)
    for (size_t i = 0; i < 3; ++i) {
        const MetricId m_id       = idxToMetric(i);
        const MetricParams& p     = params_[i];
        const MetricTickInput& mi = inputs[i];
        MetricState& st           = states_[i];

        // Update t_last_valid first if a fresh GOOD value arrived
        if (mi.value.has_value() && mi.quality == Quality::GOOD && mi.is_fresh_sample) {
            st.t_last_valid   = t_now;
            st.has_valid_ever = true;
        }

        const bool not_stale = st.has_valid_ever && ((t_now - st.t_last_valid) <= p.T_stale + 1e-9);
        const bool reliable  = mi.value.has_value() && (mi.quality == Quality::GOOD) && not_stale;

        if (!reliable) {
            this_cand[i] = AlertLevel::GREEN;
            st.unrel_time += dt;
            Quality reason_q = mi.quality;
            if (mi.quality == Quality::GOOD) {
                reason_q = (!not_stale && st.has_valid_ever) ? Quality::STALE : Quality::INVALID;
            }
            st.output_state  = AlertLevel::UNRELIABLE;
            st.last_reason_q = reason_q;
            st.last_z        = std::nullopt;

            // Timer reset after T_unrel_reset (held_level kept for display)
            if (st.unrel_time + 1e-9 >= p.T_unrel_reset) {
                if (st.level != AlertLevel::GREEN) {
                    // Entering UNRELIABLE did not close the episode; T_unrel_reset closes it
                    AlertEvent ev{};
                    ev.t_s              = in.t_s;
                    ev.alert_id         = st.active_alert_id;
                    ev.kind             = AlertKind::RESOLVED;
                    ev.metric           = m_id;
                    ev.level            = AlertLevel::GREEN;
                    ev.previous_level   = st.level;
                    ev.value            = mi.value;
                    ev.z                = std::nullopt;
                    ev.baseline_version = baseline_.version;
                    ev.activity_group   = activityBaselineGroup(in.activity);
                    ev.activity         = in.activity;
                    ev.quality          = reason_q;
                    ev.rule             = st.active_rule.empty() ? "baseline_deviation" : st.active_rule;
                    ev.reason           = "reset: signal unreliable";
                    ev.started_at_t_s   = st.episode_start_t_s;
                    ev.started_epoch_s  = st.episode_start_epoch_s;
                    out.events.push_back(std::move(ev));
                }
                st.amber_t    = 0.0;
                st.red_t      = 0.0;
                st.clear_t    = 0.0;
                st.in_amber_t = 0.0;
                st.level      = AlertLevel::GREEN;
                st.active_alert_id.clear();
                st.active_rule.clear();
            }

            // Continuous unreliability while monitoring -> monitoring_degraded AMBER system alert
            if (in.monitoring && (st.unrel_time + 1e-9 >= p.T_degraded) && !st.degraded_raised) {
                st.degraded_raised        = true;
                st.degraded_alert_id      = makeAlertId(MetricId::SYSTEM, in.epoch_s, in.t_s, rand_seed);
                st.degraded_start_t_s     = in.t_s;
                st.degraded_start_epoch_s = (in.epoch_s > 0) ? in.epoch_s : in.t_s;

                char reason_buf[128];
                std::snprintf(reason_buf, sizeof(reason_buf),
                              "%s signal unreliable (%s) for %.0f s while monitoring",
                              toString(m_id), toString(reason_q), st.unrel_time);

                AlertEvent ev{};
                ev.t_s              = in.t_s;
                ev.alert_id         = st.degraded_alert_id;
                ev.kind             = AlertKind::RAISED;
                ev.metric           = MetricId::SYSTEM;
                ev.level            = AlertLevel::AMBER;
                ev.previous_level   = AlertLevel::GREEN;
                ev.activity_group   = activityBaselineGroup(in.activity);
                ev.activity         = in.activity;
                ev.quality          = reason_q;
                ev.rule             = "monitoring_degraded";
                ev.reason           = reason_buf;
                ev.started_at_t_s   = st.degraded_start_t_s;
                ev.started_epoch_s  = st.degraded_start_epoch_s;
                out.events.push_back(std::move(ev));
            }
            continue;
        }

        // Metric is reliable on this tick
        st.unrel_time    = 0.0;
        st.last_reason_q = Quality::GOOD;
        if (st.degraded_raised) {
            st.degraded_raised = false;
            AlertEvent ev{};
            ev.t_s              = in.t_s;
            ev.alert_id         = st.degraded_alert_id;
            ev.kind             = AlertKind::RESOLVED;
            ev.metric           = MetricId::SYSTEM;
            ev.level            = AlertLevel::GREEN;
            ev.previous_level   = AlertLevel::AMBER;
            ev.activity_group   = activityBaselineGroup(in.activity);
            ev.activity         = in.activity;
            ev.quality          = Quality::GOOD;
            ev.rule             = "monitoring_degraded";
            ev.reason           = std::string(toString(m_id)) + " signal reliability restored";
            ev.started_at_t_s   = st.degraded_start_t_s;
            ev.started_epoch_s  = st.degraded_start_epoch_s;
            out.events.push_back(std::move(ev));
            st.degraded_alert_id.clear();
        }

        const double x = *mi.value;
        const std::optional<BaselineGroupStats> b_opt = metric_baselines[i]->forActivity(in.activity);
        std::optional<double> z_val;
        double d = 0.0;
        if (b_opt.has_value()) {
            const double s = std::max(b_opt->scale, p.scale_floor);
            const double z = (x - b_opt->center) / s;
            z_val = z;
            d = p.two_sided ? std::fabs(z) : std::max(0.0, -z);
        }
        st.last_z = z_val;

        const AlertLevel net = evaluateSafetyNet(i, x);
        const AlertLevel z_level = (d + 1e-12 >= p.z_red)   ? AlertLevel::RED
                                 : (d + 1e-12 >= p.z_amber) ? AlertLevel::AMBER
                                                            : AlertLevel::GREEN;
        const AlertLevel cand = maxAlertLevel(net, z_level);
        this_cand[i] = cand;

        const std::string base_rule = (net == cand && net != AlertLevel::GREEN)
            ? "safety_net"
            : "baseline_deviation";

        // Multi-sensor agreement: check OTHER metrics' previous-tick candidate >= AMBER
        int other_amber = 0;
        for (size_t j = 0; j < 3; ++j) {
            if (j == i) continue;
            if (prev_cand_[j] == AlertLevel::AMBER || prev_cand_[j] == AlertLevel::RED) {
                ++other_amber;
            }
        }
        const double k = (other_amber >= 1 && (cand == AlertLevel::AMBER || cand == AlertLevel::RED))
            ? 0.5
            : 1.0;

        st.amber_t = (cand == AlertLevel::AMBER || cand == AlertLevel::RED) ? (st.amber_t + dt) : 0.0;
        st.red_t   = (cand == AlertLevel::RED) ? (st.red_t + dt) : 0.0;

        const AlertLevel prev_level = st.level;
        bool transitioned = false;
        AlertKind ev_kind = AlertKind::RAISED;
        std::string ev_rule = base_rule;

        if (st.level == AlertLevel::GREEN) {
            if (st.red_t + 1e-9 >= p.T_red * k) {
                st.level     = AlertLevel::RED;
                ev_kind      = AlertKind::RAISED;
                ev_rule      = (k < 1.0 && st.red_t + 1e-9 < p.T_red) ? "multi_sensor" : base_rule;
                transitioned = true;
            } else if (st.amber_t + 1e-9 >= p.T_amber * k) {
                st.level     = AlertLevel::AMBER;
                ev_kind      = AlertKind::RAISED;
                ev_rule      = (k < 1.0 && st.amber_t + 1e-9 < p.T_amber) ? "multi_sensor" : base_rule;
                transitioned = true;
            }
        } else if (st.level == AlertLevel::AMBER) {
            st.in_amber_t += dt;
            if (st.red_t + 1e-9 >= p.T_red * k) {
                st.level     = AlertLevel::RED;
                ev_kind      = AlertKind::ESCALATED;
                ev_rule      = (k < 1.0 && st.red_t + 1e-9 < p.T_red) ? "multi_sensor" : base_rule;
                transitioned = true;
            } else if (st.in_amber_t + 1e-9 >= p.T_escalate) {
                st.level     = AlertLevel::RED;
                ev_kind      = AlertKind::ESCALATED;
                ev_rule      = "persistent_amber";
                transitioned = true;
            } else {
                const bool exiting = (d < (p.z_amber - p.hyst)) && (net == AlertLevel::GREEN);
                st.clear_t = exiting ? (st.clear_t + dt) : 0.0;
                if (st.clear_t + 1e-9 >= p.T_clear) {
                    st.level     = AlertLevel::GREEN;
                    ev_kind      = AlertKind::RESOLVED;
                    ev_rule      = st.active_rule.empty() ? base_rule : st.active_rule;
                    transitioned = true;
                }
            }
        } else if (st.level == AlertLevel::RED) {
            const bool exiting = (d < (p.z_red - p.hyst)) &&
                                 (net != AlertLevel::RED);
            st.clear_t = exiting ? (st.clear_t + dt) : 0.0;
            if (st.clear_t + 1e-9 >= p.T_clear) {
                st.level     = AlertLevel::AMBER;
                ev_kind      = AlertKind::DEESCALATED;
                ev_rule      = st.active_rule.empty() ? base_rule : st.active_rule;
                transitioned = true;
            }
        }

        if (transitioned) {
            st.clear_t = 0.0;
            if (st.level == AlertLevel::AMBER) {
                st.in_amber_t = 0.0;
            }

            if (prev_level == AlertLevel::GREEN) {
                // Open new episode
                st.active_alert_id       = makeAlertId(m_id, in.epoch_s, in.t_s, rand_seed);
                st.episode_start_t_s     = in.t_s;
                st.episode_start_epoch_s = (in.epoch_s > 0) ? in.epoch_s : in.t_s;
            }
            if (st.level != AlertLevel::GREEN) {
                st.active_rule = ev_rule;
            }

            char reason_buf[160];
            if (ev_kind == AlertKind::RESOLVED) {
                std::snprintf(reason_buf, sizeof(reason_buf),
                              "%s %.1f %s returned within normal range for %.0f s",
                              toString(m_id), x, metricDisplayUnit(i), p.T_clear);
            } else if (z_val.has_value() && ev_rule != "safety_net") {
                std::snprintf(reason_buf, sizeof(reason_buf),
                              "%s %.1f %s (z=%+.2f vs %s baseline, rule=%s)",
                              toString(m_id), x, metricDisplayUnit(i), *z_val,
                              activityBaselineGroup(in.activity), ev_rule.c_str());
            } else {
                std::snprintf(reason_buf, sizeof(reason_buf),
                              "%s %.1f %s triggered %s (%s)",
                              toString(m_id), x, metricDisplayUnit(i),
                              toString(st.level), ev_rule.c_str());
            }

            AlertEvent ev{};
            ev.t_s              = in.t_s;
            ev.alert_id         = st.active_alert_id;
            ev.kind             = ev_kind;
            ev.metric           = m_id;
            ev.level            = st.level;
            ev.previous_level   = prev_level;
            ev.value            = x;
            ev.z                = z_val;
            ev.has_baseline     = b_opt.has_value();
            if (b_opt.has_value()) {
                ev.baseline_used = *b_opt;
            }
            ev.baseline_version = baseline_.version;
            ev.activity_group   = activityBaselineGroup(in.activity);
            ev.activity         = in.activity;
            ev.quality          = Quality::GOOD;
            ev.rule             = ev_rule;
            ev.reason           = reason_buf;
            ev.started_at_t_s   = st.episode_start_t_s;
            ev.started_epoch_s  = st.episode_start_epoch_s;
            out.events.push_back(std::move(ev));

            if (st.level == AlertLevel::GREEN) {
                st.active_alert_id.clear();
                st.active_rule.clear();
                st.in_amber_t = 0.0;
            }
        }

        st.held_level   = st.level;
        st.output_state = st.level;
    }

    prev_cand_ = this_cand;

    auto packOut = [&](size_t idx) -> MetricEvalOutput {
        const MetricState& st = states_[idx];
        MetricEvalOutput mo{};
        mo.state           = st.output_state;
        mo.level           = st.level;
        mo.held_level      = st.held_level;
        mo.reason_q        = st.last_reason_q;
        mo.z               = st.last_z;
        mo.degraded_active = st.degraded_raised;
        return mo;
    };

    out.hr   = packOut(kIdxHr);
    out.spo2 = packOut(kIdxSpo2);
    out.temp = packOut(kIdxTemp);

    // Overall status (ALERT_ENGINE_SPEC.md §4):
    // RED if any metric RED; else AMBER if any AMBER (including system alerts);
    // else UNRELIABLE if any of hr/spo2/temp is UNRELIABLE; else GREEN.
    const bool any_red = (out.hr.state == AlertLevel::RED) ||
                         (out.spo2.state == AlertLevel::RED) ||
                         (out.temp.state == AlertLevel::RED) ||
                         (external_sys_level_ == AlertLevel::RED);

    const bool any_amber = (out.hr.state == AlertLevel::AMBER) ||
                           (out.spo2.state == AlertLevel::AMBER) ||
                           (out.temp.state == AlertLevel::AMBER) ||
                           states_[0].degraded_raised ||
                           states_[1].degraded_raised ||
                           states_[2].degraded_raised ||
                           (external_sys_level_ == AlertLevel::AMBER);

    const bool any_unrel = (out.hr.state == AlertLevel::UNRELIABLE) ||
                           (out.spo2.state == AlertLevel::UNRELIABLE) ||
                           (out.temp.state == AlertLevel::UNRELIABLE);

    if (any_red)        out.overall = AlertLevel::RED;
    else if (any_amber) out.overall = AlertLevel::AMBER;
    else if (any_unrel) out.overall = AlertLevel::UNRELIABLE;
    else                out.overall = AlertLevel::GREEN;

    return out;
}

}  // namespace hw2
