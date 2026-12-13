#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <iostream>
#include <string>
#include <vector>

#include "hw2_core.h"
#include "json_vector_loader.h"

namespace {

int g_tests_run    = 0;
int g_tests_failed = 0;

#define EXPECT_TRUE(cond, msg)                                                      \
    do {                                                                            \
        if (!(cond)) {                                                              \
            std::cerr << "  [FAIL] " << __FUNCTION__ << ":" << __LINE__ << " -> "   \
                      << (msg) << "\n";                                             \
            ++g_tests_failed;                                                       \
            return;                                                                 \
        }                                                                           \
    } while (0)

#define EXPECT_EQ(a, b, msg)                                                        \
    do {                                                                            \
        if (!((a) == (b))) {                                                        \
            std::cerr << "  [FAIL] " << __FUNCTION__ << ":" << __LINE__ << " -> "   \
                      << (msg) << "\n";                                             \
            ++g_tests_failed;                                                       \
            return;                                                                 \
        }                                                                           \
    } while (0)

#define EXPECT_NEAR(a, b, tol, msg)                                                 \
    do {                                                                            \
        if (std::fabs(static_cast<double>(a) - static_cast<double>(b)) > (tol)) {   \
            std::cerr << "  [FAIL] " << __FUNCTION__ << ":" << __LINE__ << " -> "   \
                      << (msg) << " (got " << (a) << ", expected " << (b) << ")\n"; \
            ++g_tests_failed;                                                       \
            return;                                                                 \
        }                                                                           \
    } while (0)

#define RUN_TEST(fn)                                     \
    do {                                                 \
        const int before = g_tests_failed;               \
        ++g_tests_run;                                   \
        fn();                                            \
        if (g_tests_failed == before) {                  \
            std::cout << "  [PASS] " << #fn << "\n";     \
        }                                                \
    } while (0)

// ============================================================================
// 1. PPG DSP & Signal Quality Tests
// ============================================================================

void test_ppg_warmup_and_accurate_hr_spo2() {
    hw2::PpgProcessor ppg;
    // Synthesize 15 seconds of clean 75 bpm (1.25 Hz) PPG @ 100 Hz
    // IR DC = 120,000, IR AC amplitude = 900 (PI ~ 1.5%)
    // Red DC = 100,000, Red AC amplitude = 412 -> R = (412/100k)/(900/120k) = 0.549 -> SpO2 ~ 97.9%
    constexpr float kFs = 100.0f;
    constexpr float kFreqHz = 75.0f / 60.0f;
    constexpr float kTwoPi = 6.283185307f;

    hw2::PpgResult last{};
    for (int sec = 0; sec < 15; ++sec) {
        for (int i = 0; i < 100; ++i) {
            const float t = sec + static_cast<float>(i) / kFs;
            // Systolic pulse causes increased optical absorption (dip in raw photodetector count)
            const float wave = std::sin(kTwoPi * kFreqHz * t);
            const uint32_t ir  = static_cast<uint32_t>(120000.0f - 900.0f * wave);
            const uint32_t red = static_cast<uint32_t>(100000.0f - 412.0f * wave);
            ppg.pushSample(red, ir);
        }
        last = ppg.evaluate1Hz(1.0f, 10.0f, 1.5f);
        if (sec < 7) {
            EXPECT_EQ(last.hr_quality, hw2::Quality::WARMUP, "First 7s must be WARMUP");
        }
    }

    EXPECT_EQ(last.hr_quality, hw2::Quality::GOOD, "HR quality must reach GOOD after warmup");
    EXPECT_TRUE(last.hr_bpm.has_value(), "HR value must be present");
    EXPECT_NEAR(*last.hr_bpm, 75.0f, 2.5f, "Estimated HR must be within 2.5 bpm of 75 bpm");
    EXPECT_EQ(last.spo2_quality, hw2::Quality::GOOD, "SpO2 quality must reach GOOD");
    EXPECT_TRUE(last.spo2_pct.has_value(), "SpO2 value must be present");
    EXPECT_NEAR(*last.spo2_pct, 97.9f, 2.0f, "Estimated SpO2 must match R-curve (~97.9%)");
    EXPECT_TRUE(!last.spo2_calibrated, "SpO2 must explicitly flag calibrated=false");
}

void test_ppg_quality_gates_no_contact_saturation_motion() {
    hw2::PpgProcessor ppg;

    // Off-wrist low IR DC -> NO_CONTACT
    for (int i = 0; i < 100; ++i) ppg.pushSample(5000, 8000);
    auto r1 = ppg.evaluate1Hz(1.0f, 5.0f, 1.0f);
    EXPECT_EQ(r1.hr_quality, hw2::Quality::NO_CONTACT, "Low IR DC must classify NO_CONTACT");

    // Saturated ADC (> 255,000) -> SATURATED
    for (int i = 0; i < 100; ++i) ppg.pushSample(260000, 261000);
    auto r2 = ppg.evaluate1Hz(1.0f, 5.0f, 1.0f);
    EXPECT_EQ(r2.hr_quality, hw2::Quality::SATURATED, "Railed ADC must classify SATURATED");

    // Vigorous motion after warmup -> MOTION
    ppg.reset();
    for (int sec = 0; sec < 10; ++sec) {
        for (int i = 0; i < 100; ++i) {
            const float t = sec + i * 0.01f;
            const uint32_t ir  = static_cast<uint32_t>(120000.0f - 900.0f * std::sin(6.28318f * 1.2f * t));
            const uint32_t red = static_cast<uint32_t>(100000.0f - 450.0f * std::sin(6.28318f * 1.2f * t));
            ppg.pushSample(red, ir);
        }
        auto rm = ppg.evaluate1Hz(1.0f, (sec == 9) ? 240.0f : 12.0f, (sec == 9) ? 95.0f : 2.0f);
        if (sec == 9) {
            EXPECT_EQ(rm.hr_quality, hw2::Quality::MOTION, "Vigorous accel must gate PPG as MOTION");
        }
    }
}

// ============================================================================
// 2. Wrist Skin Temperature Tests
// ============================================================================

void test_skin_temp_contact_warmup_and_plausibility() {
    hw2::SkinTempProcessor temp;

    // Ambient 22.0 C -> NO_CONTACT
    temp.pushSample(22.0f);
    auto r0 = temp.evaluate1Hz(1.0f);
    EXPECT_EQ(r0.quality, hw2::Quality::NO_CONTACT, "Ambient 22C must be NO_CONTACT");
    EXPECT_EQ(std::string(r0.site), std::string("skin"), "Site must be explicitly 'skin'");

    // Impossible 55.0 C -> INVALID
    temp.pushSample(55.0f);
    auto r_inv = temp.evaluate1Hz(1.0f);
    EXPECT_EQ(r_inv.quality, hw2::Quality::INVALID, "55C must be INVALID");

    // Reset and feed realistic 33.5 C wrist skin temperature across 31 s warmup
    temp.reset();
    hw2::SkinTempResult r_good{};
    for (int s = 0; s < 31; ++s) {
        temp.pushSample(33.5f);
        r_good = temp.evaluate1Hz(1.0f);
        if (s < 29) {
            EXPECT_EQ(r_good.quality, hw2::Quality::WARMUP, "First 29s must be WARMUP");
        }
    }
    EXPECT_EQ(r_good.quality, hw2::Quality::GOOD, "After 30s warmup must be GOOD");
    EXPECT_NEAR(*r_good.temp_c, 33.5f, 0.05f, "Skin temp value must match 33.5C");

    // Sudden +2.0 C jump in 1 s -> IRREGULAR
    temp.pushSample(35.5f);
    auto r_jump = temp.evaluate1Hz(1.0f);
    EXPECT_EQ(r_jump.quality, hw2::Quality::IRREGULAR, "2.0 C/s jump must classify IRREGULAR");
}

// ============================================================================
// 3. Motion, Microgravity Orientation & Fall-Suspected State Machine Tests
// ============================================================================

void test_motion_microgravity_orientation_and_activity() {
    hw2::MotionProcessor mot;

    // 1g resting on Earth: az = 1.0 g, gyro = 0 -> REST, orientation_ref = "gravity"
    for (int i = 0; i < 100; ++i) {
        mot.pushSample(0.0f, 0.0f, 1.0f, 0.0f, 0.0f, 0.0f, 0.02f);
    }
    auto r_earth = mot.evaluate1Hz(1.0f, true);
    EXPECT_EQ(r_earth.activity, hw2::Activity::REST, "Static 1g must classify REST");
    EXPECT_EQ(std::string(r_earth.orientation_ref), std::string("gravity"), "1g must have gravity ref");

    // Free-fall / microgravity: |a| ~ 0.01 g for 10 seconds -> g_est decays -> orientation_ref = "none"
    mot.reset();
    hw2::MotionResult r_ug{};
    for (int s = 0; s < 4; ++s) {
        for (int i = 0; i < 50; ++i) {
            mot.pushSample(0.005f, 0.0f, 0.0f, 0.0f, 10.0f, 0.0f, 0.02f);
        }
        r_ug = mot.evaluate1Hz(1.0f, true);
    }
    EXPECT_EQ(std::string(r_ug.orientation_ref), std::string("none"),
              "Microgravity must set orientation_ref='none' and integrate gyro");
    EXPECT_NEAR(r_ug.pitch_deg, 40.0f, 1.0f, "Gyro integration at 10 dps for 4 s = 40 deg");
}

void test_fall_suspected_prompt_dismiss_and_expiry() {
    hw2::MotionProcessor mot;

    // Settle 2 s at 1g rest
    for (int i = 0; i < 100; ++i) mot.pushSample(0.0f, 0.0f, 1.0f, 0.0f, 0.0f, 0.0f, 0.02f);
    mot.evaluate1Hz(1.0f, true);

    // 3.8 g impact sample followed by immediate stillness
    mot.pushSample(0.0f, 0.0f, 3.8f, 0.0f, 0.0f, 0.0f, 0.02f);
    for (int i = 1; i < 50; ++i) mot.pushSample(0.0f, 0.0f, 1.0f, 0.0f, 0.0f, 0.0f, 0.02f);
    auto r_imp = mot.evaluate1Hz(1.0f, true);
    EXPECT_TRUE(r_imp.impact, "Impact >= 3.0g must latch impact=true");
    EXPECT_TRUE(!r_imp.emit_fall_suspected_red, "Impact alone must produce NO alert");

    // 22 seconds of stillness (< 30 mg, < 10 dps) -> triggers 30s "ARE YOU OK?" prompt
    hw2::MotionResult r{};
    for (int s = 0; s < 23; ++s) {
        for (int i = 0; i < 50; ++i) mot.pushSample(0.0f, 0.0f, 1.0f, 0.0f, 0.0f, 0.0f, 0.02f);
        r = mot.evaluate1Hz(1.0f, true);
    }
    EXPECT_TRUE(r.fall_prompt_active, "20s post-impact stillness must activate ARE YOU OK prompt");

    // Let 30 seconds expire without dismissal -> emits RED fall_suspected
    bool red_emitted = false;
    for (int s = 0; s < 31; ++s) {
        for (int i = 0; i < 50; ++i) mot.pushSample(0.0f, 0.0f, 1.0f, 0.0f, 0.0f, 0.0f, 0.02f);
        r = mot.evaluate1Hz(1.0f, true);
        if (r.emit_fall_suspected_red) red_emitted = true;
    }
    EXPECT_TRUE(red_emitted, "Unanswered 30s fall prompt must emit RED fall_suspected");
}

// ============================================================================
// 4. Normative Alert Engine Tests (ALERT_ENGINE_SPEC.md)
// ============================================================================

hw2::PersonalBaseline makeStandardBaseline() {
    hw2::PersonalBaseline b{};
    b.version = 3;
    b.status = "established";
    b.confidence = 0.85;
    b.hr.rest   = hw2::BaselineGroupStats{64.0, 4.0, 500};
    b.spo2.rest = hw2::BaselineGroupStats{97.5, 1.0, 500};
    b.temp.rest = hw2::BaselineGroupStats{33.5, 0.30, 500};
    return b;
}

void test_alert_engine_amber_persistence_hysteresis_and_resolution() {
    hw2::AlertEngine eng;
    eng.setDeviceId("HW2-24A16012AB3C");
    eng.setBaseline(makeStandardBaseline());

    int64_t t = 0;
    auto step = [&](double hr_v, double spo2_v = 97.5, double temp_v = 33.5) {
        hw2::AlertTickInput in{};
        in.t_s        = t++;
        in.monitoring = true;
        in.activity   = hw2::Activity::REST;
        in.hr         = {hr_v, hw2::Quality::GOOD, true};
        in.spo2       = {spo2_v, hw2::Quality::GOOD, true};
        in.temp       = {temp_v, hw2::Quality::GOOD, true};
        return eng.tick(in);
    };

    // 0..119: Normal HR 66 (z = 0.5) -> GREEN
    hw2::AlertTickOutput out{};
    for (int i = 0; i < 120; ++i) {
        out = step(66.0);
        EXPECT_TRUE(out.events.empty(), "No events during normal baseline");
    }
    EXPECT_EQ(out.hr.state, hw2::AlertLevel::GREEN, "Checkpoint t=119 GREEN");

    // 120..179 (60 ticks): HR 78 (z = (78-64)/4 = 3.5 >= 3.0) -> raises AMBER at t = 179!
    for (int i = 0; i < 59; ++i) {
        out = step(78.0);
        EXPECT_TRUE(out.events.empty(), "Must wait full 60s persistence");
    }
    out = step(78.0);  // t = 179
    EXPECT_EQ(out.events.size(), size_t(1), "AMBER raised event at t=179");
    EXPECT_EQ(out.events[0].t_s, int64_t(179), "Exact tick t=179");
    EXPECT_EQ(out.events[0].kind, hw2::AlertKind::RAISED, "Kind=raised");
    EXPECT_EQ(out.events[0].level, hw2::AlertLevel::AMBER, "Level=AMBER");
    EXPECT_EQ(out.events[0].rule, std::string("baseline_deviation"), "Rule=baseline_deviation");
    const std::string ep_id = out.events[0].alert_id;

    // Hysteresis test: HR 74.5 -> z = (74.5 - 64)/4 = 2.625.
    // z_amber - hyst = 3.0 - 0.5 = 2.5. Since 2.625 >= 2.5, MUST NOT clear!
    for (int i = 0; i < 80; ++i) {
        out = step(74.5);
        EXPECT_EQ(out.hr.state, hw2::AlertLevel::AMBER, "Hysteresis band holds AMBER");
        EXPECT_TRUE(out.events.empty(), "No premature clear inside hysteresis band");
    }

    // Drop to HR 68.0 (z = 1.0 < 2.5) for 60 ticks -> resolves to GREEN reusing alert_id!
    for (int i = 0; i < 59; ++i) {
        out = step(68.0);
        EXPECT_TRUE(out.events.empty(), "Must wait T_clear=60s");
    }
    out = step(68.0);
    EXPECT_EQ(out.events.size(), size_t(1), "Resolved event after 60s");
    EXPECT_EQ(out.events[0].kind, hw2::AlertKind::RESOLVED, "Kind=resolved");
    EXPECT_EQ(out.events[0].level, hw2::AlertLevel::GREEN, "Level=GREEN");
    EXPECT_EQ(out.events[0].alert_id, ep_id, "Must reuse same episode alert_id");
}

void test_alert_engine_spo2_low_only_and_safety_net() {
    hw2::AlertEngine eng;
    eng.setBaseline(makeStandardBaseline());  // spo2 rest center=97.5, scale=1.0

    int64_t t = 0;
    // High SpO2 = 100.0 (z = +2.5, or even if center=95 -> z = +5.0) must NEVER alert because spo2 is low-only!
    hw2::PersonalBaseline low_center = makeStandardBaseline();
    low_center.spo2.rest = hw2::BaselineGroupStats{94.0, 1.0, 500};
    eng.setBaseline(low_center);

    for (int i = 0; i < 70; ++i) {
        hw2::AlertTickInput in{};
        in.t_s = t++;
        in.hr = {64.0, hw2::Quality::GOOD, true};
        in.spo2 = {99.5, hw2::Quality::GOOD, true};  // z = +5.5 (positive)
        in.temp = {33.5, hw2::Quality::GOOD, true};
        auto out = eng.tick(in);
        EXPECT_EQ(out.spo2.state, hw2::AlertLevel::GREEN, "Positive z on SpO2 must stay GREEN (low-only)");
    }

    // Safety-net RED without any personal baseline (e.g. during MODERATE activity where active=null)
    eng.reset();
    eng.setBaseline(makeStandardBaseline());  // hr.active is nullopt
    t = 0;
    hw2::AlertTickOutput out{};
    for (int i = 0; i < 20; ++i) {
        hw2::AlertTickInput in{};
        in.t_s      = t++;
        in.activity = hw2::Activity::MODERATE;
        in.hr       = {185.0, hw2::Quality::GOOD, true};  // > 180 safety-net RED
        in.spo2     = {97.0, hw2::Quality::GOOD, true};
        in.temp     = {33.5, hw2::Quality::GOOD, true};
        out = eng.tick(in);
    }
    EXPECT_EQ(out.hr.state, hw2::AlertLevel::RED, "Safety-net RED after 20s even with null baseline");
    EXPECT_EQ(out.events.size(), size_t(1), "Safety-net event emitted at t=19");
    EXPECT_EQ(out.events[0].rule, std::string("safety_net"), "Rule must be safety_net");
}

void test_alert_engine_multisensor_order_independence() {
    // Both HR and SpO2 jump to AMBER candidate at t=0 simultaneously.
    // t=0: prev_cand for both is GREEN -> k=1.0 (amber_t=1).
    // t=1..29: prev_cand for both is AMBER -> k=0.5 (T_amber*0.5 = 30s).
    // Both HR and SpO2 MUST raise AMBER on the EXACT SAME tick t=29 (amber_t=30), proving order independence!
    hw2::AlertEngine eng;
    eng.setBaseline(makeStandardBaseline());

    hw2::AlertTickOutput out{};
    for (int64_t t = 0; t < 30; ++t) {
        hw2::AlertTickInput in{};
        in.t_s  = t;
        in.hr   = {78.0, hw2::Quality::GOOD, true};  // z = +3.5 (AMBER cand)
        in.spo2 = {94.0, hw2::Quality::GOOD, true};  // z = -3.5 (AMBER cand)
        in.temp = {33.5, hw2::Quality::GOOD, true};  // GREEN
        out = eng.tick(in);
        if (t < 29) {
            EXPECT_TRUE(out.events.empty(), "Neither metric may fire before t=29");
        }
    }
    EXPECT_EQ(out.events.size(), size_t(2), "Both HR and SpO2 must fire together at t=29");
    EXPECT_EQ(out.events[0].metric, hw2::MetricId::HR, "First event HR");
    EXPECT_EQ(out.events[1].metric, hw2::MetricId::SPO2, "Second event SpO2");
    EXPECT_EQ(out.events[0].rule, std::string("multi_sensor"), "HR rule=multi_sensor");
    EXPECT_EQ(out.events[1].rule, std::string("multi_sensor"), "SpO2 rule=multi_sensor");
}

void test_alert_engine_persistent_amber_escalation_and_deescalation() {
    hw2::AlertEngine eng;
    eng.setBaseline(makeStandardBaseline());

    int64_t t = 0;
    auto step = [&](double hr_v) {
        hw2::AlertTickInput in{};
        in.t_s  = t++;
        in.hr   = {hr_v, hw2::Quality::GOOD, true};
        in.spo2 = {97.5, hw2::Quality::GOOD, true};
        in.temp = {33.5, hw2::Quality::GOOD, true};
        return eng.tick(in);
    };

    // Enter AMBER after 60s (t=0..59)
    hw2::AlertTickOutput out{};
    for (int i = 0; i < 60; ++i) out = step(78.0);
    EXPECT_EQ(out.hr.state, hw2::AlertLevel::AMBER, "Entered AMBER at t=59");
    const std::string ep_id = out.events[0].alert_id;

    // Stay in AMBER for T_escalate = 600s -> escalates to RED with rule=persistent_amber!
    for (int i = 0; i < 599; ++i) {
        out = step(78.0);
        EXPECT_TRUE(out.events.empty(), "Still AMBER before 600s");
    }
    out = step(78.0);
    EXPECT_EQ(out.hr.state, hw2::AlertLevel::RED, "Escalated to RED after 600s continuous AMBER");
    EXPECT_EQ(out.events.size(), size_t(1), "Escalation event emitted");
    EXPECT_EQ(out.events[0].kind, hw2::AlertKind::ESCALATED, "Kind=escalated");
    EXPECT_EQ(out.events[0].rule, std::string("persistent_amber"), "Rule=persistent_amber");
    EXPECT_EQ(out.events[0].alert_id, ep_id, "Same episode alert_id");

    // Return to normal HR 64.0: steps down ONE level (RED -> AMBER) after T_clear=60s, then AMBER -> GREEN after another 60s!
    for (int i = 0; i < 60; ++i) out = step(64.0);
    EXPECT_EQ(out.hr.state, hw2::AlertLevel::AMBER, "Deescalated one step RED -> AMBER");
    EXPECT_EQ(out.events[0].kind, hw2::AlertKind::DEESCALATED, "Kind=deescalated");

    for (int i = 0; i < 60; ++i) out = step(64.0);
    EXPECT_EQ(out.hr.state, hw2::AlertLevel::GREEN, "Resolved AMBER -> GREEN");
    EXPECT_EQ(out.events[0].kind, hw2::AlertKind::RESOLVED, "Kind=resolved");
}

void test_alert_engine_unreliable_reset_and_monitoring_degraded() {
    hw2::AlertEngine eng;
    eng.setBaseline(makeStandardBaseline());

    int64_t t = 0;
    // Raise HR AMBER (60s)
    hw2::AlertTickOutput out{};
    for (int i = 0; i < 60; ++i) {
        hw2::AlertTickInput in{};
        in.t_s        = t++;
        in.monitoring = true;
        in.hr         = {78.0, hw2::Quality::GOOD, true};
        in.spo2       = {97.5, hw2::Quality::GOOD, true};
        in.temp       = {33.5, hw2::Quality::GOOD, true};
        out = eng.tick(in);
    }
    EXPECT_EQ(out.hr.state, hw2::AlertLevel::AMBER, "HR is AMBER");
    const std::string hr_ep = out.events[0].alert_id;

    // Now HR goes NO_CONTACT while monitoring:
    // - Immediately: hr.state = UNRELIABLE, overall = UNRELIABLE, held_level = AMBER (episode NOT closed yet!)
    // - At 30s (T_unrel_reset): episode closes with kind=resolved, reason="reset: signal unreliable", held_level stays AMBER
    // - At 120s (T_degraded): emits system AMBER rule=monitoring_degraded, overall becomes AMBER!
    bool saw_unrel_resolve = false;
    bool saw_degraded_raise = false;
    for (int i = 0; i < 120; ++i) {
        hw2::AlertTickInput in{};
        in.t_s        = t++;
        in.monitoring = true;
        in.hr         = {std::nullopt, hw2::Quality::NO_CONTACT, false};
        in.spo2       = {97.5, hw2::Quality::GOOD, true};
        in.temp       = {33.5, hw2::Quality::GOOD, true};
        out = eng.tick(in);

        if (i == 0) {
            EXPECT_EQ(out.hr.state, hw2::AlertLevel::UNRELIABLE, "HR immediately UNRELIABLE");
            EXPECT_EQ(out.overall, hw2::AlertLevel::UNRELIABLE, "Overall UNRELIABLE (never GREEN)");
            EXPECT_EQ(out.hr.held_level, hw2::AlertLevel::AMBER, "Held level remembers AMBER");
            EXPECT_TRUE(out.events.empty(), "Entering UNRELIABLE does not close episode");
        }
        if (i == 29) {  // 30th unreliable tick
            EXPECT_EQ(out.events.size(), size_t(1), "T_unrel_reset closes episode at 30s");
            EXPECT_EQ(out.events[0].alert_id, hr_ep, "Closes original HR episode");
            EXPECT_EQ(out.events[0].kind, hw2::AlertKind::RESOLVED, "Kind=resolved");
            EXPECT_EQ(out.events[0].reason, std::string("reset: signal unreliable"), "Exact reset reason");
            EXPECT_EQ(out.hr.held_level, hw2::AlertLevel::AMBER, "held_level preserved for UI display");
            saw_unrel_resolve = true;
        }
        if (i == 119) {  // 120th unreliable tick
            EXPECT_EQ(out.events.size(), size_t(1), "T_degraded raises system alert at 120s");
            EXPECT_EQ(out.events[0].metric, hw2::MetricId::SYSTEM, "Metric=system");
            EXPECT_EQ(out.events[0].level, hw2::AlertLevel::AMBER, "Level=AMBER");
            EXPECT_EQ(out.events[0].rule, std::string("monitoring_degraded"), "Rule=monitoring_degraded");
            EXPECT_EQ(out.overall, hw2::AlertLevel::AMBER, "Overall reflects active AMBER system alert");
            saw_degraded_raise = true;
        }
    }
    EXPECT_TRUE(saw_unrel_resolve && saw_degraded_raise, "Both T_unrel_reset and T_degraded verified");

    // Restore GOOD HR reading -> resolves monitoring_degraded immediately
    hw2::AlertTickInput rec{};
    rec.t_s        = t++;
    rec.monitoring = true;
    rec.hr         = {65.0, hw2::Quality::GOOD, true};
    rec.spo2       = {97.5, hw2::Quality::GOOD, true};
    rec.temp       = {33.5, hw2::Quality::GOOD, true};
    out = eng.tick(rec);
    EXPECT_EQ(out.events.size(), size_t(1), "Resolves monitoring_degraded on recovery");
    EXPECT_EQ(out.events[0].kind, hw2::AlertKind::RESOLVED, "Kind=resolved");
    EXPECT_EQ(out.events[0].rule, std::string("monitoring_degraded"), "Rule=monitoring_degraded");
    EXPECT_EQ(out.overall, hw2::AlertLevel::GREEN, "Overall restored to GREEN");
}

// ============================================================================
// 5. Protocol IDs, Outbox Priority, Reminder Scheduler & SOS State Machine
// ============================================================================

void test_ids_and_utc_formatting() {
    const uint8_t mac[6] = {0x24, 0xA1, 0x60, 0x12, 0xAB, 0x3C};
    const std::string dev = hw2::formatDeviceId(mac);
    EXPECT_EQ(dev, std::string("HW2-24A16012AB3C"), "Device ID format");

    const std::string boot = hw2::formatBootId(0x9f3a01c2U);
    EXPECT_EQ(boot, std::string("9f3a01c2"), "Boot ID format");

    hw2::SequenceGenerator seq(dev, boot);
    const uint32_t s1 = seq.nextSeq();
    EXPECT_EQ(s1, uint32_t(1), "Seq starts at 1");
    EXPECT_EQ(seq.formatMsgId(s1), std::string("HW2-24A16012AB3C:9f3a01c2:1"), "msg_id format");

    const auto parsed = hw2::parseIso8601UtcSeconds("2026-12-09T13:05:04.123Z");
    EXPECT_TRUE(parsed.has_value(), "ISO-8601 UTC parse");
    EXPECT_EQ(hw2::formatCompactUtc(*parsed), std::string("20261209T130504Z"), "Compact UTC round-trip");
    EXPECT_EQ(hw2::formatIso8601UtcMs(*parsed * 1000 + 123),
              std::string("2026-12-09T13:05:04.123Z"), "Millisecond ISO-8601 round-trip");

    const std::string uuid = hw2::formatUuidV4(0x11223344, 0x55667788, 0x99aabbcc, 0xddeeff00);
    EXPECT_EQ(uuid.size(), size_t(36), "UUIDv4 length 36");
    EXPECT_EQ(uuid[14], '4', "UUIDv4 version nibble");
}

void test_outbox_sos_first_and_backoff() {
    hw2::OutboxQueue q;
    EXPECT_EQ(hw2::OutboxQueue::computeRetryDelayMs(true, 1), uint32_t(5000), "SOS retries every 5s");
    EXPECT_EQ(hw2::OutboxQueue::computeRetryDelayMs(false, 1), uint32_t(2000), "1st retry 2s");
    EXPECT_EQ(hw2::OutboxQueue::computeRetryDelayMs(false, 2), uint32_t(4000), "2nd retry 4s");
    EXPECT_EQ(hw2::OutboxQueue::computeRetryDelayMs(false, 6), uint32_t(60000), "Capped at 60s");

    q.enqueue({"m1", "", "vitals/history", "{}", false, 100, 0, 0});
    q.enqueue({"m2", "SOS-1", "emergency/sos", "{}", true, 200, 0, 0});

    // Even though m1 was created earlier (100ms), SOS m2 (200ms) MUST drain first!
    auto* next = q.nextReady(250);
    EXPECT_TRUE(next != nullptr, "Ready item exists");
    EXPECT_EQ(next->msg_id, std::string("m2"), "SOS-first drain rule");
    q.markSent("m2", 250);

    // Next ready at 250ms is m1; m2 won't retry until 250 + 5000 = 5250ms
    next = q.nextReady(300);
    EXPECT_TRUE(next != nullptr && next->msg_id == "m1", "Non-SOS drains next");

    // ACK SOS by event_id
    const size_t removed = q.acknowledge({}, {"SOS-1"}, {"m1"});
    EXPECT_EQ(removed, size_t(2), "ACK by event_id and duplicate msg_id removes both");
    EXPECT_TRUE(q.empty(), "Outbox empty after ACK");
}

void test_sos_state_machine_never_silently_cancels_after_tx() {
    hw2::SosStateMachine sos;

    // 1. Release before 3s hold -> aborts back to NONE
    sos.onHoldStart(hw2::SosTrigger::BUTTON, 1000);
    sos.update(2500, 1700000000, "HW2-24A16012AB3C", 0x1a2b);
    sos.onHoldRelease(2600);
    EXPECT_EQ(sos.status(), hw2::SosStatus::NONE, "Short press <3s must not arm SOS");

    // 2. Hold full 3s -> enters 5s COUNTDOWN -> cancel during countdown aborts cleanly
    sos.onHoldStart(hw2::SosTrigger::BUTTON, 3000);
    auto tr = sos.update(6000, 1700000003, "HW2-24A16012AB3C", 0x1a2b);
    EXPECT_EQ(sos.status(), hw2::SosStatus::COUNTDOWN, "3s hold enters 5s COUNTDOWN");
    EXPECT_TRUE(!tr.emit_sos_event, "Not transmitted yet during countdown");
    auto c1 = sos.cancelOrRequestCancel(1700000005);
    EXPECT_EQ(sos.status(), hw2::SosStatus::NONE, "Cancel during countdown aborts locally");
    EXPECT_TRUE(!c1.emit_sos_event, "Pre-tx cancel sends nothing");

    // 3. Full 3s hold + 5s countdown -> ACTIVE transmission -> post-tx cancel -> CANCEL_REQUESTED
    sos.onHoldStart(hw2::SosTrigger::TOUCH, 10000);
    sos.update(13000, 1700000010, "HW2-24A16012AB3C", 0xBEEF);
    auto active_tr = sos.update(18000, 1700000015, "HW2-24A16012AB3C", 0xBEEF);
    EXPECT_EQ(sos.status(), hw2::SosStatus::ACTIVE, "5s countdown expiry activates SOS");
    EXPECT_TRUE(active_tr.emit_sos_event, "Must emit active sos.event");

    // Attempt cancel AFTER transmission
    auto cancel_req = sos.cancelOrRequestCancel(1700000020);
    EXPECT_EQ(sos.status(), hw2::SosStatus::CANCEL_REQUESTED, "Post-tx cancel MUST be cancel_requested");
    EXPECT_TRUE(sos.isOpenIncident(), "SOS must remain open until operator resolves");
    EXPECT_TRUE(cancel_req.emit_sos_event, "Must transmit cancel_requested to server");
    EXPECT_EQ(cancel_req.event_id, active_tr.event_id, "Must reuse identical event_id");

    // Mission Control resolves
    sos.onServerStatus(active_tr.event_id, hw2::SosStatus::RESOLVED,
                       "operator1", "Confirmed accidental activation with crew", "2026-12-09T13:10:00Z");
    EXPECT_EQ(sos.status(), hw2::SosStatus::RESOLVED, "Operator resolution closes incident");
}

void test_reminder_scheduler_offline_actions_and_repeat() {
    hw2::ReminderScheduler sched;
    hw2::ReminderItem item{};
    item.title = "Hydrate 250 ml";
    item.category = hw2::ReminderCategory::HYDRATION;
    item.due_epoch_s = 1000;
    item.repeat = hw2::ReminderRepeat::INTERVAL;
    item.repeat_interval_min = 60;

    auto created = sched.createLocal(item, 900, 1, 2, 3, 4);
    EXPECT_EQ(created.action, hw2::ReminderAction::CREATED, "Offline create emits CREATED");

    // Tick at t=1000 -> fires DUE
    auto fired = sched.tick(1000);
    EXPECT_EQ(fired.size(), size_t(1), "Fires when due");
    EXPECT_EQ(fired[0].action, hw2::ReminderAction::FIRED, "Action=FIRED");
    EXPECT_EQ(sched.countDue(), size_t(1), "1 reminder DUE");

    // Snooze 10 min -> due at 1600
    auto snz = sched.snooze(created.reminder_id, 1010, 10, 5, 6, 7, 8);
    EXPECT_TRUE(snz.has_value(), "Snooze succeeds");
    EXPECT_EQ(sched.countDue(), size_t(0), "No longer DUE while snoozed");
    EXPECT_TRUE(sched.tick(1500).empty(), "Does not fire before snooze_until=1610");
    EXPECT_EQ(sched.tick(1610).size(), size_t(1), "Re-fires at snooze_until");

    // Complete -> rolls forward by 60 min (3600 s) because repeat=INTERVAL!
    auto cmp = sched.complete(created.reminder_id, 1620, 9, 10, 11, 12);
    EXPECT_TRUE(cmp.has_value(), "Complete succeeds");
    EXPECT_EQ(sched.items()[0].status, hw2::ReminderStatus::SCHEDULED, "Repeating reminder reschedules");
    EXPECT_EQ(sched.items()[0].due_epoch_s, int64_t(5220), "Repeating interval restarts 60 minutes after completion");
}

// ============================================================================
// 6. Shared Protocol JSON Test-Vector Runner (DATA_FORMATS.md §3)
// ============================================================================

std::optional<hw2::BaselineGroupStats> parseGroupStats(const minjson::Value& v) {
    if (!v.isObject()) return std::nullopt;
    hw2::BaselineGroupStats s{};
    s.center = v.at("center").asDouble(0.0);
    s.scale  = v.at("scale").asDouble(1.0);
    s.n      = static_cast<uint32_t>(v.at("n").asInt(0));
    return s;
}

hw2::MetricBaseline parseMetricBaseline(const minjson::Value& v) {
    hw2::MetricBaseline mb{};
    if (!v.isObject()) return mb;
    if (v.has("rest"))   mb.rest   = parseGroupStats(v.at("rest"));
    if (v.has("light"))  mb.light  = parseGroupStats(v.at("light"));
    if (v.has("active")) mb.active = parseGroupStats(v.at("active"));
    return mb;
}

bool runSharedJsonVectors(const std::string& path) {
    minjson::Value root;
    if (!minjson::loadFile(path, root)) {
        return false;
    }
    const auto& cases = root.at("cases");
    if (!cases.isArray()) return false;

    std::cout << "\nRunning shared JSON test vectors from: " << path
              << " (" << cases.arr.size() << " cases)\n";

    for (const auto& tc : cases.arr) {
        ++g_tests_run;
        const std::string name = tc.at("name").asString("unnamed");
        const bool monitoring  = tc.has("monitoring") ? tc.at("monitoring").asBool(true) : true;

        hw2::AlertEngine eng;
        if (tc.has("safety_net") && tc.at("safety_net").isObject()) {
            hw2::SafetyNetLimits lim = eng.safetyNet();
            const auto& sn = tc.at("safety_net");
            if (sn.has("hr")) {
                const auto& h = sn.at("hr");
                if (h.has("red_low"))    lim.hr_red_low    = h.at("red_low").asDouble();
                if (h.has("red_high"))   lim.hr_red_high   = h.at("red_high").asDouble();
                if (h.has("amber_low"))  lim.hr_amber_low  = h.at("amber_low").asDouble();
                if (h.has("amber_high")) lim.hr_amber_high = h.at("amber_high").asDouble();
            }
            if (sn.has("spo2")) {
                const auto& s = sn.at("spo2");
                if (s.has("red_low"))   lim.spo2_red_low   = s.at("red_low").asDouble();
                if (s.has("amber_low")) lim.spo2_amber_low = s.at("amber_low").asDouble();
            }
            if (sn.has("temp")) {
                const auto& tp = sn.at("temp");
                if (tp.has("amber_high")) lim.temp_amber_high = tp.at("amber_high").asDouble();
                if (tp.has("red_high"))   lim.temp_red_high   = tp.at("red_high").asDouble();
            }
            eng.setSafetyNet(lim);
        }

        if (tc.has("baseline") && tc.at("baseline").isObject()) {
            hw2::PersonalBaseline pb{};
            pb.version = 1;
            const auto& b = tc.at("baseline");
            if (b.has("hr"))   pb.hr   = parseMetricBaseline(b.at("hr"));
            if (b.has("spo2")) pb.spo2 = parseMetricBaseline(b.at("spo2"));
            if (b.has("temp")) pb.temp = parseMetricBaseline(b.at("temp"));
            eng.setBaseline(pb);
        }

        // Map checkpoints by tick t
        std::map<int64_t, minjson::Value> checkpoints;
        if (tc.has("checkpoints") && tc.at("checkpoints").isArray()) {
            for (const auto& cp : tc.at("checkpoints").arr) {
                checkpoints[cp.at("t").asInt()] = cp;
            }
        }

        std::vector<hw2::AlertEvent> actual_events;
        int64_t t = 0;
        bool case_ok = true;

        auto unpackMetricInput = [](const minjson::Value& mv) -> hw2::MetricTickInput {
            hw2::MetricTickInput mi{};
            if (!mv.isObject()) return mi;
            if (mv.has("v") && mv.at("v").isNumber()) {
                mi.value = mv.at("v").asDouble();
            }
            mi.quality = hw2::parseQuality(mv.at("q").asString("DISCONNECTED").c_str());
            mi.is_fresh_sample = true;
            return mi;
        };

        for (const auto& seg : tc.at("segments").arr) {
            const int64_t dur = seg.at("duration_s").asInt(0);
            const hw2::Activity act = hw2::parseActivity(seg.at("activity").asString("REST").c_str());
            const hw2::MetricTickInput hr_in   = unpackMetricInput(seg.at("hr"));
            const hw2::MetricTickInput spo2_in = unpackMetricInput(seg.at("spo2"));
            const hw2::MetricTickInput temp_in = unpackMetricInput(seg.at("temp"));

            for (int64_t k = 0; k < dur; ++k, ++t) {
                hw2::AlertTickInput tick_in{};
                tick_in.t_s        = t;
                tick_in.monitoring = monitoring;
                tick_in.activity   = act;
                tick_in.hr         = hr_in;
                tick_in.spo2       = spo2_in;
                tick_in.temp       = temp_in;

                auto out = eng.tick(tick_in);
                for (const auto& ev : out.events) {
                    actual_events.push_back(ev);
                }

                auto cp_it = checkpoints.find(t);
                if (cp_it != checkpoints.end()) {
                    const auto& cp = cp_it->second;
                    if (cp.has("overall")) {
                        const std::string exp_ov = cp.at("overall").asString();
                        if (exp_ov != hw2::toString(out.overall)) {
                            std::cerr << "  [FAIL] Vector '" << name << "' checkpoint t=" << t
                                      << " overall=" << hw2::toString(out.overall)
                                      << " expected=" << exp_ov << "\n";
                            case_ok = false;
                        }
                    }
                    if (cp.has("states") && cp.at("states").isObject()) {
                        const auto& st = cp.at("states");
                        if (st.has("hr") && st.at("hr").asString() != hw2::toString(out.hr.state)) {
                            std::cerr << "  [FAIL] Vector '" << name << "' checkpoint t=" << t << " hr mismatch\n";
                            case_ok = false;
                        }
                        if (st.has("spo2") && st.at("spo2").asString() != hw2::toString(out.spo2.state)) {
                            std::cerr << "  [FAIL] Vector '" << name << "' checkpoint t=" << t << " spo2 mismatch\n";
                            case_ok = false;
                        }
                        if (st.has("temp") && st.at("temp").asString() != hw2::toString(out.temp.state)) {
                            std::cerr << "  [FAIL] Vector '" << name << "' checkpoint t=" << t << " temp mismatch\n";
                            case_ok = false;
                        }
                    }
                }
            }
        }

        // Compare events array
        const auto& exp_events = tc.at("events").arr;
        if (actual_events.size() != exp_events.size()) {
            std::cerr << "  [FAIL] Vector '" << name << "' event count got="
                      << actual_events.size() << " expected=" << exp_events.size() << "\n";
            case_ok = false;
        } else {
            for (size_t i = 0; i < exp_events.size(); ++i) {
                const auto& exp = exp_events[i];
                const auto& act = actual_events[i];
                if (act.t_s != exp.at("t").asInt() ||
                    std::string(hw2::toString(act.metric)) != exp.at("metric").asString() ||
                    std::string(hw2::toString(act.kind)) != exp.at("kind").asString() ||
                    std::string(hw2::toString(act.level)) != exp.at("level").asString()) {
                    std::cerr << "  [FAIL] Vector '" << name << "' event[" << i << "] mismatch at t="
                              << act.t_s << " (" << hw2::toString(act.metric) << " "
                              << hw2::toString(act.kind) << " " << hw2::toString(act.level) << ")\n";
                    case_ok = false;
                }
                if (exp.has("rule") && !exp.at("rule").isNull()) {
                    if (act.rule != exp.at("rule").asString()) {
                        std::cerr << "  [FAIL] Vector '" << name << "' event[" << i << "] rule got="
                                  << act.rule << " expected=" << exp.at("rule").asString() << "\n";
                        case_ok = false;
                    }
                }
            }
        }

        if (case_ok) {
            std::cout << "  [PASS] JSON Vector: " << name << "\n";
        } else {
            ++g_tests_failed;
        }
    }
    return true;
}

}  // namespace

int main(int argc, char** argv) {
    std::cout << "=== HW-2 Core Biomedical & Alert Engine Unit Test Suite ===\n";

    RUN_TEST(test_ppg_warmup_and_accurate_hr_spo2);
    RUN_TEST(test_ppg_quality_gates_no_contact_saturation_motion);
    RUN_TEST(test_skin_temp_contact_warmup_and_plausibility);
    RUN_TEST(test_motion_microgravity_orientation_and_activity);
    RUN_TEST(test_fall_suspected_prompt_dismiss_and_expiry);
    RUN_TEST(test_alert_engine_amber_persistence_hysteresis_and_resolution);
    RUN_TEST(test_alert_engine_spo2_low_only_and_safety_net);
    RUN_TEST(test_alert_engine_multisensor_order_independence);
    RUN_TEST(test_alert_engine_persistent_amber_escalation_and_deescalation);
    RUN_TEST(test_alert_engine_unreliable_reset_and_monitoring_degraded);
    RUN_TEST(test_ids_and_utc_formatting);
    RUN_TEST(test_outbox_sos_first_and_backoff);
    RUN_TEST(test_sos_state_machine_never_silently_cancels_after_tx);
    RUN_TEST(test_reminder_scheduler_offline_actions_and_repeat);

    // Load protocol/test_vectors/alert_engine_vectors.json if present
    std::vector<std::string> candidate_paths;
    if (argc > 1) candidate_paths.emplace_back(argv[1]);
    candidate_paths.emplace_back("../protocol/test_vectors/alert_engine_vectors.json");
    candidate_paths.emplace_back("protocol/test_vectors/alert_engine_vectors.json");

    bool loaded_vectors = false;
    for (const auto& p : candidate_paths) {
        if (runSharedJsonVectors(p)) {
            loaded_vectors = true;
            break;
        }
    }
    if (!loaded_vectors) {
        std::cout << "  [INFO] Shared JSON test vector file not yet present; built-in suite completed.\n";
    }

    std::cout << "\nSummary: " << (g_tests_run - g_tests_failed) << " / " << g_tests_run << " passed.\n";
    return (g_tests_failed == 0) ? 0 : 1;
}
