#include "ui_manager.h"

#include <esp_system.h>
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>

#include "audio_manager.h"

namespace hw2_app {

namespace {

// Deep-space RGB565 palette with mint telemetry and semantic alert colors.
constexpr uint16_t kColBg          = 0x0008;  // Near-black space field
constexpr uint16_t kColHeaderBg    = 0x10A5;  // Midnight blue header
constexpr uint16_t kColCard        = 0x1129;  // Elevated navy panel
constexpr uint16_t kColCardSel     = 0x21AE;  // Selected panel
constexpr uint16_t kColBorder      = 0x326F;  // Cool blue panel outline
constexpr uint16_t kColCyan        = 0x56F9;  // Bright mint telemetry accent
constexpr uint16_t kColBlue        = 0x3D5F;  // Orbital blue action accent
constexpr uint16_t kColViolet      = 0xA45F;  // Violet sensor accent
constexpr uint16_t kColText        = 0xF7BE;  // Crisp off-white
constexpr uint16_t kColTextMuted   = 0xA5D3;  // Muted cool silver
constexpr uint16_t kColGreen       = 0x2D89;  // Nominal emerald (NEVER used for UNRELIABLE)
constexpr uint16_t kColAmber       = 0xFD40;  // Caution amber
constexpr uint16_t kColRed         = 0xF945;  // Warning/SOS crimson
constexpr uint16_t kColUnrelBg     = 0x4228;  // Distinct slate grey for UNRELIABLE
constexpr uint16_t kColUnrelStripe = 0x6B6D;  // Diagonal hazard stripe grey
constexpr hw2::ReminderCategory kCustomReminderCats[7] = {
    hw2::ReminderCategory::MEDICATION, hw2::ReminderCategory::HYDRATION,
    hw2::ReminderCategory::EXERCISE, hw2::ReminderCategory::HEALTH_CHECK,
    hw2::ReminderCategory::SLEEP, hw2::ReminderCategory::MISSION_TASK,
    hw2::ReminderCategory::CUSTOM
};
constexpr int64_t kCustomReminderOffsetsS[5] = {300, 900, 1800, 3600, 14400};
constexpr const char* kCustomReminderOffsetLabels[5] = {
    "5 minutes", "15 minutes", "30 minutes", "1 hour", "4 hours"
};

constexpr const char* kPageShortNames[9] = {
    "HM", "VT", "MO", "HL", "RM", "AI", "CM", "SO", "ST"
};

bool touchCalibrationSane(const uint16_t cal[5]) {
    // TFT_eSPI stores [raw origin X, raw span X, raw origin Y, raw span Y, flags].
    // A very narrow span makes every normal press convert outside the display.
    return cal[1] >= 1000 && cal[1] <= 4095 &&
           cal[3] >= 1000 && cal[3] <= 4095 &&
           cal[0] < 4095 && cal[2] < 4095 && cal[4] <= 7;
}

uint32_t fnv1aMix(uint32_t h, uint32_t v) {
    h ^= (v & 0xFFU);        h *= 16777619U;
    h ^= ((v >> 8) & 0xFFU); h *= 16777619U;
    h ^= ((v >> 16) & 0xFFU); h *= 16777619U;
    h ^= ((v >> 24) & 0xFFU); h *= 16777619U;
    return h;
}

uint32_t fnv1aStr(uint32_t h, const std::string& s) {
    for (unsigned char c : s) {
        h ^= c;
        h *= 16777619U;
    }
    return h;
}

const char* shortQualityReason(hw2::Quality q, bool monitoring) {
    if (!monitoring) return "STOPPED";
    switch (q) {
        case hw2::Quality::GOOD:          return "GOOD";
        case hw2::Quality::WARMUP:        return "WARMUP";
        case hw2::Quality::NO_CONTACT:    return "NO_CONTACT";
        case hw2::Quality::LOW_PERFUSION: return "LOW_PERF";
        case hw2::Quality::MOTION:        return "MOTION";
        case hw2::Quality::IRREGULAR:     return "IRREGULAR";
        case hw2::Quality::SATURATED:     return "SATURATED";
        case hw2::Quality::DISCONNECTED:  return "DISCONN";
        case hw2::Quality::STALE:         return "STALE";
        case hw2::Quality::INVALID:       return "INVALID";
    }
    return "INVALID";
}

const char* shortFallState(hw2::FallDetectState fs) {
    switch (fs) {
        case hw2::FallDetectState::IDLE:             return "IDLE";
        case hw2::FallDetectState::WAIT_STILLNESS:   return "IMPACT->WAIT";
        case hw2::FallDetectState::VERIFY_STILLNESS: return "STILL VERIFY";
        case hw2::FallDetectState::PROMPT_COUNTDOWN: return "PROMPT 30s";
        case hw2::FallDetectState::ALERT_TRIGGERED:  return "RED FALL!";
    }
    return "IDLE";
}

void formatTiltDirection(bool imu_ok, float pitch_deg, float roll_deg,
                         char* out, size_t out_size) {
    if (!imu_ok) {
        std::snprintf(out, out_size, "IMU OFFLINE");
        return;
    }
    // Corrected to match the user's physical orientation check:
    // pitch + / - maps to right / left; roll - / + maps to forward / backward.
    const bool forward  = roll_deg <= -5.0f;
    const bool backward = roll_deg >= 5.0f;
    const bool right    = pitch_deg >= 5.0f;
    const bool left     = pitch_deg <= -5.0f;
    const char* pitch = forward ? "FORWARD" : (backward ? "BACKWARD" : nullptr);
    const char* roll  = right ? "RIGHT" : (left ? "LEFT" : nullptr);
    if (pitch && roll) std::snprintf(out, out_size, "%s + %s", pitch, roll);
    else if (pitch)    std::snprintf(out, out_size, "%s", pitch);
    else if (roll)     std::snprintf(out, out_size, "%s", roll);
    else               std::snprintf(out, out_size, "LEVEL");
}

std::vector<size_t> activeReminderIndices(const std::vector<hw2::ReminderItem>& reminders) {
    std::vector<size_t> indices;
    indices.reserve(reminders.size());
    for (size_t i = 0; i < reminders.size(); ++i) {
        const auto status = reminders[i].status;
        if (status != hw2::ReminderStatus::COMPLETED &&
            status != hw2::ReminderStatus::DISMISSED &&
            status != hw2::ReminderStatus::CANCELLED) indices.push_back(i);
    }
    return indices;
}

void formatLocalHhMm(int64_t epoch_s, int32_t tz_offset_min, hw2::TimeSource src, char* out, size_t n) {
    if (src == hw2::TimeSource::UPTIME) {
        const uint32_t up = static_cast<uint32_t>(epoch_s);
        std::snprintf(out, n, "+%02u:%02u", (up / 60) % 100, up % 60);
        return;
    }
    const int64_t local_s = epoch_s + static_cast<int64_t>(tz_offset_min) * 60;
    const hw2::UtcDateTime dt = hw2::epochMsToUtc(local_s * 1000);
    std::snprintf(out, n, "%02d:%02d", dt.hour, dt.minute);
}

// Wraps text cleanly into lines of max_cols characters
std::vector<std::string> wrapTextLines(const std::string& text, size_t max_cols) {
    std::vector<std::string> lines;
    if (text.empty()) return lines;
    size_t pos = 0;
    while (pos < text.size() && lines.size() < 32) {
        if (text[pos] == ' ') { ++pos; continue; }
        size_t nl = text.find('\n', pos);
        size_t limit = std::min(text.size(), pos + max_cols);
        if (nl != std::string::npos && nl <= limit) {
            lines.push_back(text.substr(pos, nl - pos));
            pos = nl + 1;
            continue;
        }
        if (limit < text.size()) {
            size_t sp = text.rfind(' ', limit);
            if (sp != std::string::npos && sp > pos) {
                lines.push_back(text.substr(pos, sp - pos));
                pos = sp + 1;
                continue;
            }
        }
        lines.push_back(text.substr(pos, limit - pos));
        pos = limit;
    }
    return lines;
}

}  // namespace

UiManager& UiManager::instance() {
    static UiManager s_inst;
    return s_inst;
}

void UiManager::begin() {
    pinMode(hw2_cfg::kPinTouchIrq, INPUT_PULLUP);

    tft_.init();
    tft_.setRotation(1);  // 320x240 landscape
    tft_.fillScreen(kColBg);
    tft_.setTextWrap(false);

#ifdef TOUCH_CS
    uint16_t cal[5]{300, 3500, 300, 3500, 7};
    bool reset_bad_calibration = false;
    {
        AppState& st = AppState::instance();
        StateLock lock(st.mutex());
        for (size_t i = 0; i < 5; ++i) {
            cal[i] = st.prov.touch_cal_data[i];
        }
        if (st.prov.touch_calibrated && !touchCalibrationSane(cal)) {
            const uint16_t fallback[5]{300, 3500, 300, 3500, 7};
            std::copy(std::begin(fallback), std::end(fallback), cal);
            std::copy(std::begin(fallback), std::end(fallback), st.prov.touch_cal_data.begin());
            st.prov.touch_calibrated = false;
            reset_bad_calibration = true;
        }
    }
    tft_.setTouch(cal);
    if (reset_bad_calibration) {
        Serial.println("[TOUCH] Replaced invalid saved calibration with screen-wide fallback.");
        requestSaveProvisioning();
    }
#endif

    executeTftDiagInternal();
}

void UiManager::startTask() {
    if (task_handle_) return;
    xTaskCreatePinnedToCore(taskEntry, "UITask", 8192, this,
                            hw2_cfg::kPrioUiTask, &task_handle_, hw2_cfg::kCoreApp);
}

void UiManager::requestPage(UiPage page) {
    requested_page_.store(static_cast<int8_t>(page));
}

void UiManager::notifyNewCrewMessage() {
    select_latest_msg_.store(true);
    if (currentPage() != UiPage::SOS) {
        requested_page_.store(static_cast<int8_t>(UiPage::COMMUNICATION));
    }
}

void UiManager::requestTftDiag() {
    diag_requested_.store(true);
}

void UiManager::requestTouchDiagnostics() {
    touch_diag_requested_.store(true);
}

void UiManager::requestTouchCalibration() {
    touch_cal_requested_.store(true);
}

void UiManager::requestMonitoringPreview(bool active) {
    monitoring_preview_.store(active ? 1 : 0);
}

void UiManager::taskEntry(void* arg) {
    static_cast<UiManager*>(arg)->taskLoop();
}

void UiManager::executeTftDiagInternal() {
    // Read ILI9341 RDID4 (0xD3) or RDDID (0x04) exclusively from UITask (sole SPI owner)
    uint32_t id = tft_.readcommand32(0xD3);
    if (id == 0 || id == 0xFFFFFFFFU) {
        id = tft_.readcommand32(0x04);
    }
    AppState& st = AppState::instance();
    StateLock lock(st.mutex());
    st.tft_diag_id = id;
}

void UiManager::executeTouchCalibrationInternal() {
#ifdef TOUCH_CS
    tft_.fillScreen(kColBg);
    tft_.setTextColor(kColCyan, kColBg);
    tft_.setTextDatum(MC_DATUM);
    tft_.drawString("TOUCH CORNER ARROWS TO CALIBRATE", 160, 120, 2);

    uint16_t cal[5]{};
    tft_.calibrateTouch(cal, kColCyan, kColBg, 16);
    if (!touchCalibrationSane(cal)) {
        const uint16_t fallback[5]{300, 3500, 300, 3500, 7};
        std::copy(std::begin(fallback), std::end(fallback), cal);
        Serial.println("[TOUCH] Calibration span invalid; restored screen-wide fallback.");
    }
    tft_.setTouch(cal);

    {
        AppState& st = AppState::instance();
        StateLock lock(st.mutex());
        for (size_t i = 0; i < 5; ++i) {
            st.prov.touch_cal_data[i] = cal[i];
        }
        st.prov.touch_calibrated = touchCalibrationSane(cal);
    }
    requestSaveProvisioning();
#endif
    full_redraw_ = true;
}

UiManager::Snapshot UiManager::captureSnapshot() {
    Snapshot s{};
    const uint64_t now_ms = millis();
    AppState& st = AppState::instance();
    s.now_epoch_s = st.nowUtcSeconds();
    s.time_src    = st.timeSource();

    StateLock lock(st.mutex());
    s.device_id        = st.device_id;
    s.astronaut_id     = st.config.astronaut_id;
    s.astronaut_name   = st.config.astronaut_name;
    s.tz_offset_min    = st.config.tz_offset_min;
    s.live_interval_ms = st.config.live_interval_ms;
    s.volume_pct       = st.prov.audio_volume_pct;

    s.monitoring       = st.monitoring;
    const int8_t preview_monitoring = monitoring_preview_.load();
    if (preview_monitoring >= 0) {
        s.monitoring = preview_monitoring != 0;
        if (s.monitoring == st.monitoring) {
            int8_t expected = preview_monitoring;
            monitoring_preview_.compare_exchange_strong(expected, -1);
        }
    }
    s.session_id       = st.session_id;
    s.session_samples  = st.session_samples;

    s.ppg              = st.ppg;
    s.temp             = st.temp;
    s.motion           = st.motion;
    s.alerts           = st.alerts;
    s.baseline         = st.baseline;
    s.has_baseline     = st.has_approved_baseline;
    s.battery          = st.battery;
    s.sensors          = st.sensors;
    s.link             = st.link;

    s.waveform         = st.waveform_ring;
    s.waveform_head    = st.waveform_head;
    s.acq_lat_ms       = st.acq_lat_ms;
    s.last_sensor_ms   = st.last_sensor_tick_ms;
    s.ui_lat_ms        = st.sensor_to_display_lat_ms;
    s.i2c_a_recov      = st.i2c_a_recoveries;
    s.i2c_b_recov      = st.i2c_b_recoveries;

    s.sos_status       = st.sos.status();
    s.sos_trig         = st.sos.trigger();
    s.sos_event_id     = st.sos.eventId();
    s.sos_by           = st.sos.operatorBy();
    s.sos_note         = st.sos.operatorNote();
    s.sos_hold_ms      = st.sos.holdProgressMs(now_ms);
    s.sos_countdown_ms = st.sos.countdownRemainingMs(now_ms);
    if (!st.sos_log.empty()) {
        const auto& last = st.sos_log.back();
        s.last_sos_summary = last.event_id.substr(0, std::min<size_t>(18, last.event_id.size())) +
                             " [" + hw2::toString(last.status) + "]";
    }

    s.reminders        = st.reminders.items();
    s.due_reminders    = st.reminders.countDue();

    s.crew_msgs.assign(st.crew_messages.begin(), st.crew_messages.end());
    s.unread_msgs      = st.unread_crew_messages;

    if (!st.assistant_history.empty()) {
        s.latest_turn = st.assistant_history.back();
        s.has_turn    = true;
    }
    s.assistant_pending = st.assistant_pending;
    s.pending_q         = st.pending_question;
    s.pending_elapsed_s = st.assistant_pending ? ((millis() - st.pending_req_sent_ms) / 1000) : 0;
    s.audio_recording   = st.audio_recording;
    s.audio_playing     = st.audio_playing;
    s.audio_status      = st.audio_status_msg;
    return s;
}

void UiManager::taskLoop() {
    while (true) {
        if (diag_requested_.exchange(false)) {
            executeTftDiagInternal();
        }
        if (touch_diag_requested_.exchange(false)) {
            touch_diag_enabled_ = !touch_diag_enabled_;
            last_touch_diag_ms_ = 0;
            Serial.printf("[TOUCH] Raw diagnostics %s\n", touch_diag_enabled_ ? "ON" : "OFF");
        }
        if (touch_cal_requested_.exchange(false)) {
            executeTouchCalibrationInternal();
        }

        if (select_latest_msg_.exchange(false)) {
            crew_msg_idx_ = 0;
            crew_msg_scroll_line_ = 0;
            prev_content_hash_ = 0;
        }

        const int8_t req = requested_page_.exchange(-1);
        if (req >= 0 && req < static_cast<int8_t>(UiPage::COUNT)) {
            current_page_.store(static_cast<uint8_t>(req));
            full_redraw_ = true;
        }

        Snapshot snap = captureSnapshot();

        // Auto-jump to Page 8 (SOS) whenever hardware button begins arming or countdown
        if ((snap.sos_status == hw2::SosStatus::ARMING ||
             snap.sos_status == hw2::SosStatus::COUNTDOWN) &&
            currentPage() != UiPage::SOS) {
            current_page_.store(static_cast<uint8_t>(UiPage::SOS));
            full_redraw_ = true;
        }

        pollTouch(snap);

        // Detect modal fall-prompt transition ("ARE YOU OK?")
        if (snap.motion.fall_prompt_active != prev_fall_overlay_) {
            prev_fall_overlay_ = snap.motion.fall_prompt_active;
            full_redraw_       = true;
            prev_fall_rem_s_   = 255;
        }

        if (full_redraw_) {
            tft_.fillScreen(kColBg);
            // A sparse starfield stays in the outer gutters and tile gaps, so
            // it adds a mission-console feel without competing with readings.
            static constexpr int16_t stars[][2] = {
                {2, 34}, {317, 42}, {3, 78}, {318, 92}, {2, 119}, {317, 137},
                {3, 177}, {318, 194}, {73, 24}, {246, 24}, {107, 108}, {211, 108},
                {88, 212}, {234, 212}, {29, 217}, {291, 217}
            };
            for (size_t i = 0; i < sizeof(stars) / sizeof(stars[0]); ++i) {
                const uint16_t star_color = (i % 4 == 0) ? kColCyan : kColTextMuted;
                tft_.drawPixel(stars[i][0], stars[i][1], star_color);
            }
            prev_header_hash_  = 0;
            prev_content_hash_ = 0;
        }

        if (snap.motion.fall_prompt_active) {
            renderHeader(snap, full_redraw_);
            renderFallOverlay(snap, full_redraw_);
        } else {
            renderHeader(snap, full_redraw_);
            switch (currentPage()) {
                case UiPage::HOME:          renderPageHome(snap, full_redraw_); break;
                case UiPage::VITALS:        renderPageVitals(snap, full_redraw_); break;
                case UiPage::MOTION:        renderPageMotion(snap, full_redraw_); break;
                case UiPage::HEALTH_STATUS: renderPageHealth(snap, full_redraw_); break;
                case UiPage::REMINDERS:     renderPageReminders(snap, full_redraw_); break;
                case UiPage::AI_ASSISTANT:  renderPageAssistant(snap, full_redraw_); break;
                case UiPage::COMMUNICATION: renderPageComms(snap, full_redraw_); break;
                case UiPage::SOS:           renderPageSos(snap, full_redraw_); break;
                case UiPage::SETTINGS:      renderPageSettings(snap, full_redraw_); break;
                default:                    renderPageHome(snap, full_redraw_); break;
            }
            renderFooter(full_redraw_);
        }

        full_redraw_ = false;

        // Measure actual sensor-to-TFT display latency whenever a fresh 1 Hz tick renders
        if (snap.last_sensor_ms != 0 && snap.last_sensor_ms != last_sensor_rendered_ms_) {
            last_sensor_rendered_ms_ = snap.last_sensor_ms;
            const uint32_t lat = millis() - snap.last_sensor_ms;
            AppState& st = AppState::instance();
            StateLock lock(st.mutex());
            st.sensor_to_display_lat_ms = lat;
        }

        vTaskDelay(pdMS_TO_TICKS(25));  // ~40 FPS with prompt touch feedback
    }
}

void UiManager::pollTouch(const Snapshot& snap) {
    bool down = false;
    uint16_t tx = 0, ty = 0;

#ifdef TOUCH_CS
    // Poll XPT2046 directly instead of trusting PENIRQ. Some display boards leave
    // IRQ disconnected or noisy; that must not disable touch input.
    // Calibration accepts presses at 150 Z counts; keep runtime detection below
    // that so light but valid taps are not discarded after calibration.
    down = (tft_.getTouch(&tx, &ty, 120) != 0);
    if (touch_diag_enabled_ && millis() - last_touch_diag_ms_ >= 300) {
        uint16_t raw_x = 0, raw_y = 0;
        tft_.getTouchRaw(&raw_x, &raw_y);
        const uint16_t raw_z = tft_.getTouchRawZ();
        last_touch_diag_ms_ = millis();
        Serial.printf("[TOUCH] irq=%d down=%u raw=%u,%u z=%u xy=%u,%u\n",
                      digitalRead(hw2_cfg::kPinTouchIrq), down ? 1U : 0U,
                      raw_x, raw_y, raw_z, tx, ty);
    }
#endif

    if (down) {
        tx = std::min<uint16_t>(tx, hw2_cfg::kScreenWidth - 1);
        ty = std::min<uint16_t>(ty, hw2_cfg::kScreenHeight - 1);
        last_touch_x_ = tx;
        last_touch_y_ = ty;

        if (!touch_was_down_) {
            touch_was_down_ = true;
            handleTouchDown(tx, ty, snap);
        } else {
            handleTouchHold(tx, ty, snap);
        }
    } else if (touch_was_down_) {
        touch_was_down_ = false;
        handleTouchUp(last_touch_x_, last_touch_y_, snap);
    }
}

void UiManager::handleTouchDown(uint16_t x, uint16_t y, const Snapshot& snap) {
    const uint32_t now = millis();

    // 1. Any touch while "ARE YOU OK?" fall prompt is active dismisses it immediately
    if (snap.motion.fall_prompt_active) {
        requestDismissFallPrompt();
        last_tap_ms_ = now;
        return;
    }

    // 2. SOS Page 1.3-second press-and-hold initiation (must begin immediately on touch down)
    if (currentPage() == UiPage::SOS &&
        (snap.sos_status == hw2::SosStatus::NONE || snap.sos_status == hw2::SosStatus::RESOLVED)) {
        if (x >= 30 && x <= 290 && y >= 36 && y <= 136) {
            sos_touch_holding_ = true;
            requestSosHoldStart(hw2::SosTrigger::TOUCH);
            return;
        }
    }

    // Keep taps responsive while rejecting repeated samples from a long press.
    if (now - last_tap_ms_ < 75) return;
    last_tap_ms_ = now;

    // 3. Header SOS hot-corner jump (x >= 278, y <= 22)
    if (y <= 22 && x >= 278) {
        current_page_.store(static_cast<uint8_t>(UiPage::SOS));
        full_redraw_ = true;
        return;
    }

    // 4. Footer Navigation Bar (y >= 215)
    if (y >= 215) {
        const uint8_t cur = current_page_.load();
        if (x < 45) {
            const uint8_t prev = (cur == 0) ? (static_cast<uint8_t>(UiPage::COUNT) - 1) : (cur - 1);
            current_page_.store(prev);
            kb_open_ = false;
            full_redraw_ = true;
            return;
        }
        if (x >= 275) {
            const uint8_t next = (cur + 1) % static_cast<uint8_t>(UiPage::COUNT);
            current_page_.store(next);
            kb_open_ = false;
            full_redraw_ = true;
            return;
        }
        const int tab = (static_cast<int>(x) - 46) / 25;
        if (tab >= 0 && tab < static_cast<int>(UiPage::COUNT) && tab != cur) {
            current_page_.store(static_cast<uint8_t>(tab));
            kb_open_ = false;
            full_redraw_ = true;
            return;
        }
        return;
    }

    // 5. Page-specific touch targets
    switch (currentPage()) {
        case UiPage::HOME: {
            if (y >= 26 && y <= 54) {
                if (x <= 218) {
                    if (snap.monitoring) requestStopMonitoring();
                    else                 requestStartMonitoring();
                } else {
                    current_page_.store(static_cast<uint8_t>(UiPage::SOS));
                    full_redraw_ = true;
                }
            } else if (y >= 58 && y <= 106) {
                current_page_.store(static_cast<uint8_t>(UiPage::VITALS));
                full_redraw_ = true;
            } else if (y >= 110 && y <= 158) {
                current_page_.store(static_cast<uint8_t>(x < 160 ? UiPage::MOTION : UiPage::HEALTH_STATUS));
                full_redraw_ = true;
            } else if (y >= 162 && y <= 210) {
                current_page_.store(static_cast<uint8_t>(x < 160 ? UiPage::COMMUNICATION : UiPage::REMINDERS));
                full_redraw_ = true;
            }
            break;
        }

        case UiPage::REMINDERS: {
            if (reminder_compose_open_) {
                if (reminder_time_entry_open_) {
                    if (y >= 24 && y <= 52 && x >= 260) {
                        reminder_time_entry_open_ = false;
                        prev_content_hash_ = 0;
                        return;
                    }
                    if (y >= 55 && y < 177) {
                        const int row = (y - 55) / 31;
                        const int col = (x - 70) / 60;
                        static constexpr char kDigits[3][3] = {
                            {'1','2','3'}, {'4','5','6'}, {'7','8','9'}
                        };
                        if (row >= 0 && row < 3 && col >= 0 && col < 3 && reminder_time_buffer_.size() < 4) {
                            reminder_time_buffer_.push_back(kDigits[row][col]);
                            reminder_time_invalid_ = false;
                        } else if (row == 3 && x >= 125 && x <= 185 && reminder_time_buffer_.size() < 4) {
                            reminder_time_buffer_.push_back('0');
                            reminder_time_invalid_ = false;
                        }
                        prev_content_hash_ = 0;
                        return;
                    }
                    if (y >= 180 && y <= 212) {
                        if (x < 106) reminder_time_buffer_.clear();
                        else if (x < 212 && !reminder_time_buffer_.empty()) reminder_time_buffer_.pop_back();
                        else if (x >= 212) reminder_time_entry_open_ = false;
                        reminder_time_invalid_ = false;
                        prev_content_hash_ = 0;
                        return;
                    }
                    return;
                }
                if (reminder_compose_keyboard_) {
                    if (y >= 24 && y <= 52 && x >= 260) {
                        reminder_compose_keyboard_ = false;
                        prev_content_hash_ = 0;
                        return;
                    }
                    static constexpr const char* kRows[3] = {
                        "QWERTYUIOP", "ASDFGHJKL?", "ZXCVBNM.,'"
                    };
                    if (y >= 55 && y < 172 && x >= 5 && x < 315) {
                        const int r = (y - 55) / 39;
                        const int c = (x - 5) / 31;
                        if (r >= 0 && r < 3 && c >= 0 && c < 10 && reminder_title_buffer_.size() < 32) {
                            char ch = kRows[r][c];
                            if (!reminder_title_buffer_.empty() && reminder_title_buffer_.back() != ' ' &&
                                ch >= 'A' && ch <= 'Z') ch = static_cast<char>(ch - 'A' + 'a');
                            reminder_title_buffer_.push_back(ch);
                            prev_content_hash_ = 0;
                        }
                        return;
                    }
                    if (y >= 175 && y <= 212) {
                        if (x < 58) reminder_title_buffer_.clear();
                        else if (x < 178 && reminder_title_buffer_.size() < 32) reminder_title_buffer_.push_back(' ');
                        else if (x < 246 && !reminder_title_buffer_.empty()) reminder_title_buffer_.pop_back();
                        else if (x >= 246) reminder_compose_keyboard_ = false;
                        prev_content_hash_ = 0;
                        return;
                    }
                    return;
                }

                if (y >= 25 && y <= 50 && x >= 258) {
                    reminder_compose_open_ = false;
                    reminder_title_buffer_.clear();
                    prev_content_hash_ = 0;
                    return;
                }
                if (y >= 54 && y <= 88) {
                    reminder_compose_keyboard_ = true;
                    prev_content_hash_ = 0;
                    return;
                }
                // The category and due-time controls share a row. Use the same
                // left/right hit regions as the rendered buttons; the old
                // y-only test treated taps on DUE TIME as category taps.
                if (y >= 91 && y <= 139) {
                    if (x < 158) {
                        reminder_category_index_ = (reminder_category_index_ + 1) % 7;
                    } else {
                        reminder_offset_index_ = 5;  // Absolute local time (HH:MM)
                        reminder_time_entry_open_ = true;
                        reminder_time_invalid_ = false;
                    }
                    prev_content_hash_ = 0;
                    return;
                }
                if (y >= 178 && y <= 210) {
                    if (x < 108) {
                        reminder_compose_open_ = false;
                        reminder_title_buffer_.clear();
                        prev_content_hash_ = 0;
                        return;
                    }
                    if (reminder_title_buffer_.empty()) {
                        reminder_compose_keyboard_ = true;
                        prev_content_hash_ = 0;
                        return;
                    }
                    int64_t due_epoch_s = snap.now_epoch_s + kCustomReminderOffsetsS[reminder_offset_index_ % 5];
                    if (reminder_offset_index_ == 5) {
                        if (reminder_time_buffer_.size() != 4) {
                            reminder_time_invalid_ = true;
                            reminder_time_entry_open_ = true;
                            prev_content_hash_ = 0;
                            return;
                        }
                        const int hour = (reminder_time_buffer_[0] - '0') * 10 + (reminder_time_buffer_[1] - '0');
                        const int minute = (reminder_time_buffer_[2] - '0') * 10 + (reminder_time_buffer_[3] - '0');
                        if (hour > 23 || minute > 59) {
                            reminder_time_invalid_ = true;
                            reminder_time_entry_open_ = true;
                            prev_content_hash_ = 0;
                            return;
                        }
                        const int64_t tz_s = static_cast<int64_t>(snap.tz_offset_min) * 60;
                        const int64_t local_now = snap.now_epoch_s + tz_s;
                        int64_t due_local = (local_now / 86400) * 86400 + hour * 3600 + minute * 60;
                        if (due_local <= local_now) due_local += 86400;
                        due_epoch_s = due_local - tz_s;
                    }
                    hw2::ReminderItem item{};
                    item.title = reminder_title_buffer_;
                    item.category = kCustomReminderCats[reminder_category_index_ % 7];
                    item.due_epoch_s = due_epoch_s;
                    item.repeat = hw2::ReminderRepeat::NONE;
                    hw2::ReminderEventOut ev{};
                    {
                        AppState& st = AppState::instance();
                        StateLock lock(st.mutex());
                        ev = st.reminders.createLocal(item, snap.now_epoch_s,
                                                      esp_random(), esp_random(), esp_random(), esp_random());
                    }
                    requestQueueReminderEvent(ev);
                    reminder_compose_open_ = false;
                    reminder_compose_keyboard_ = false;
                    reminder_time_entry_open_ = false;
                    reminder_time_invalid_ = false;
                    reminder_title_buffer_.clear();
                    reminder_time_buffer_.clear();
                    prev_content_hash_ = 0;
                    return;
                }
                return;
            }

            // [+ PRESET] remains a fast local shortcut; CUSTOM opens the editor.
            if (y >= 25 && y <= 50 && x >= 258) {
                reminder_compose_open_ = true;
                reminder_compose_keyboard_ = false;
                reminder_time_entry_open_ = false;
                reminder_time_invalid_ = false;
                reminder_offset_index_ = 5;
                reminder_title_buffer_.clear();
                reminder_time_buffer_.clear();
                prev_content_hash_ = 0;
                return;
            }
            if (y >= 25 && y <= 50 && x >= 200) {
                static constexpr const char* kPresetTitles[4] = {
                    "Hydrate 250 mL", "Vitals Check", "Resistive Exercise", "Scheduled Meds"
                };
                static constexpr hw2::ReminderCategory kPresetCats[4] = {
                    hw2::ReminderCategory::HYDRATION,
                    hw2::ReminderCategory::HEALTH_CHECK,
                    hw2::ReminderCategory::EXERCISE,
                    hw2::ReminderCategory::MEDICATION
                };
                static constexpr int64_t kPresetOffsetsS[4] = {1800, 3600, 7200, 14400};

                const uint8_t p = reminder_preset_ % 4;
                reminder_preset_ = (reminder_preset_ + 1) % 4;

                hw2::ReminderItem item{};
                item.title       = kPresetTitles[p];
                item.category    = kPresetCats[p];
                item.due_epoch_s = snap.now_epoch_s + kPresetOffsetsS[p];
                item.repeat      = hw2::ReminderRepeat::NONE;

                hw2::ReminderEventOut ev{};
                {
                    AppState& st = AppState::instance();
                    StateLock lock(st.mutex());
                    ev = st.reminders.createLocal(item, snap.now_epoch_s,
                                                  esp_random(), esp_random(),
                                                  esp_random(), esp_random());
                }
                requestQueueReminderEvent(ev);
                prev_content_hash_ = 0;
                return;
            }

            const auto visible = activeReminderIndices(snap.reminders);
            // Up / Down list selection
            if (x >= 278 && y >= 54 && y <= 174) {
                if (y < 114 && reminder_sel_idx_ > 0) --reminder_sel_idx_;
                else if (y >= 114 && reminder_sel_idx_ + 1 < static_cast<int>(visible.size())) ++reminder_sel_idx_;
                prev_content_hash_ = 0;
                return;
            }
            // Tap directly on one of the 3 visible rows
            if (x < 276 && y >= 54 && y <= 174 && !visible.empty()) {
                const int page_start = (reminder_sel_idx_ / 3) * 3;
                const int row = (y - 54) / 40;
                if (page_start + row < static_cast<int>(visible.size())) {
                    reminder_sel_idx_ = page_start + row;
                    prev_content_hash_ = 0;
                }
                return;
            }
            // Action buttons: COMPLETE | SNOOZE 10m | DELETE (soft-dismiss + sync)
            if (y >= 178 && y <= 210 && !visible.empty()) {
                const int visible_idx = std::max(0, std::min(reminder_sel_idx_, static_cast<int>(visible.size()) - 1));
                const int idx = static_cast<int>(visible[visible_idx]);
                const std::string rid = snap.reminders[idx].reminder_id;
                std::optional<hw2::ReminderEventOut> ev;
                {
                    AppState& st = AppState::instance();
                    StateLock lock(st.mutex());
                    if (x < 108) {
                        ev = st.reminders.complete(rid, snap.now_epoch_s,
                                                   esp_random(), esp_random(), esp_random(), esp_random());
                    } else if (x < 214) {
                        ev = st.reminders.snooze(rid, snap.now_epoch_s, 10,
                                                 esp_random(), esp_random(), esp_random(), esp_random());
                    } else {
                        ev = st.reminders.dismiss(rid, snap.now_epoch_s,
                                                  esp_random(), esp_random(), esp_random(), esp_random());
                    }
                }
                if (ev.has_value()) {
                    requestQueueReminderEvent(*ev);
                    prev_content_hash_ = 0;
                }
            }
            break;
        }

        case UiPage::AI_ASSISTANT: {
            if (!kb_open_) {
                // Scroll buttons on right side of answer viewport
                if (x >= 286 && y >= 52 && y <= 168) {
                    if (y < 110 && assistant_scroll_line_ > 0) --assistant_scroll_line_;
                    else if (y >= 110) ++assistant_scroll_line_;
                    prev_content_hash_ = 0;
                    return;
                }
                // Text-only assistant controls.
                if (y >= 176 && y <= 212 && x >= 6 && x <= 314) {
                    kb_open_ = true;
                    full_redraw_ = true;
                }
            } else {
                // QWERTY Keyboard Composer Mode
                // Top input bar [CLOSE] button (x >= 260, y = 24..52)
                if (y >= 24 && y <= 52 && x >= 260) {
                    kb_open_ = false;
                    full_redraw_ = true;
                    return;
                }
                // 3 QWERTY rows (y = 55..172, 39 px per row, 10 cols of 31 px from x=5)
                static constexpr const char* kRows[3] = {
                    "QWERTYUIOP",
                    "ASDFGHJKL?",
                    "ZXCVBNM.,'"
                };
                if (y >= 55 && y < 172 && x >= 5 && x < 315) {
                    const int r = (y - 55) / 39;
                    const int c = (x - 5) / 31;
                    if (r >= 0 && r < 3 && c >= 0 && c < 10 && kb_buffer_.size() < 96) {
                        char ch = kRows[r][c];
                        // Auto-lowercase after first char for natural questions
                        if (!kb_buffer_.empty() && kb_buffer_.back() != ' ' && ch >= 'A' && ch <= 'Z') {
                            ch = static_cast<char>(ch - 'A' + 'a');
                        }
                        kb_buffer_.push_back(ch);
                        prev_content_hash_ = 0;
                    }
                    return;
                }
                // Bottom editing bar (y = 175..212): [CLR] [SPACE] [BKSP] [SEND]
                if (y >= 175 && y <= 212) {
                    if (x < 58) {
                        kb_buffer_.clear();
                        prev_content_hash_ = 0;
                    } else if (x < 178) {
                        if (kb_buffer_.size() < 96) kb_buffer_.push_back(' ');
                        prev_content_hash_ = 0;
                    } else if (x < 246) {
                        if (!kb_buffer_.empty()) kb_buffer_.pop_back();
                        prev_content_hash_ = 0;
                    } else {
                        if (!kb_buffer_.empty()) {
                            requestSendAssistantText(kb_buffer_, false);
                            kb_buffer_.clear();
                            assistant_scroll_line_ = 0;
                            kb_open_ = false;
                            full_redraw_ = true;
                        }
                    }
                }
            }
            break;
        }

        case UiPage::COMMUNICATION: {
            if (!snap.crew_msgs.empty() && crew_msg_idx_ < static_cast<int>(snap.crew_msgs.size())) {
                const auto& message = snap.crew_msgs[crew_msg_idx_];
                const auto lines = wrapTextLines(message.text, 36);
                const int max_scroll = std::max(0, static_cast<int>(lines.size()) - 6);
                if (y >= 122 && y <= 158 && x >= 264 && crew_msg_scroll_line_ > 0) {
                    crew_msg_scroll_line_ = std::max(0, crew_msg_scroll_line_ - 4);
                    prev_content_hash_ = 0;
                } else if (y >= 160 && y <= 202 && x >= 264 && crew_msg_scroll_line_ < max_scroll) {
                    crew_msg_scroll_line_ = std::min(max_scroll, crew_msg_scroll_line_ + 4);
                    prev_content_hash_ = 0;
                } else if (y >= 82 && y <= 110) {
                    if (x >= 216 && x < 264 && crew_msg_idx_ > 0) {
                        --crew_msg_idx_;
                        crew_msg_scroll_line_ = 0;
                        prev_content_hash_ = 0;
                    } else if (x >= 266 && crew_msg_idx_ + 1 < static_cast<int>(snap.crew_msgs.size())) {
                        ++crew_msg_idx_;
                        crew_msg_scroll_line_ = 0;
                        prev_content_hash_ = 0;
                    }
                }
            }
            break;
        }

        case UiPage::SOS: {
            if (snap.sos_status == hw2::SosStatus::COUNTDOWN) {
                // Giant accidental-trigger CANCEL button during 5s countdown
                if (y >= 112 && y <= 206) {
                    requestCancelOrRequestCancelSos();
                    prev_content_hash_ = 0;
                }
            } else if (snap.sos_status == hw2::SosStatus::ACTIVE ||
                       snap.sos_status == hw2::SosStatus::RECEIVED ||
                       snap.sos_status == hw2::SosStatus::ACKNOWLEDGED) {
                // Post-send REQUEST CANCEL button (sends cancel_requested, never silently deletes)
                if (y >= 168 && y <= 208 && x >= 24 && x <= 296) {
                    requestCancelOrRequestCancelSos();
                    prev_content_hash_ = 0;
                }
            } else if (snap.sos_status == hw2::SosStatus::RESOLVED) {
                if (y >= 168 && y <= 208) {
                    AppState& st = AppState::instance();
                    StateLock lock(st.mutex());
                    st.sos.clearIfResolved();
                    prev_content_hash_ = 0;
                }
            }
            break;
        }

        case UiPage::SETTINGS: {
            // Row 1 (y = 28..62): Volume [-], [+], [TEST]
            if (y >= 28 && y <= 62) {
                AppState& st = AppState::instance();
                bool changed = false;
                {
                    StateLock lock(st.mutex());
                    int v = st.prov.audio_volume_pct;
                    if (x >= 96 && x < 142) {
                        v = std::max(0, v - 10);
                        st.prov.audio_volume_pct = static_cast<uint8_t>(v);
                        changed = true;
                    } else if (x >= 214 && x < 260) {
                        v = std::min<int>(HW2_AUDIO_MAX_VOLUME, v + 10);
                        st.prov.audio_volume_pct = static_cast<uint8_t>(v);
                        changed = true;
                    }
                }
                if (changed) {
                    requestSaveProvisioning();
                    prev_content_hash_ = 0;
                } else if (x >= 264) {
                    requestPlayTonePattern(4);
                }
            }
            // Row 2 (y = 66..98): Live interval [1s] [2s] [5s] and [CAL TOUCH]
            else if (y >= 66 && y <= 98) {
                uint32_t new_iv = 0;
                if (x >= 96 && x < 138)       new_iv = 1000;
                else if (x >= 142 && x < 184) new_iv = 2000;
                else if (x >= 188 && x < 230) new_iv = 5000;
                else if (x >= 236) {
                    requestTouchCalibration();
                    return;
                }
                if (new_iv > 0) {
                    AppState& st = AppState::instance();
                    StateLock lock(st.mutex());
                    st.config.live_interval_ms = new_iv;
                    prev_content_hash_ = 0;
                }
            }
            break;
        }

        default:
            break;
    }
}

void UiManager::handleTouchHold(uint16_t x, uint16_t y, const Snapshot& /*snap*/) {
    if (sos_touch_holding_) {
        // Abort 3s hold if finger slides off the SOS button
        if (x < 20 || x > 300 || y < 28 || y > 148) {
            sos_touch_holding_ = false;
            requestSosHoldRelease();
        }
    }
}

void UiManager::handleTouchUp(uint16_t /*x*/, uint16_t /*y*/, const Snapshot& /*snap*/) {
    if (sos_touch_holding_) {
        sos_touch_holding_ = false;
        requestSosHoldRelease();
    }
}

// ============================================================================
// Aerospace Primitives & Custom Geometric Icons
// ============================================================================

uint16_t UiManager::alertColor(hw2::AlertLevel lvl, bool monitoring) const {
    if (!monitoring) return kColUnrelBg;
    switch (lvl) {
        case hw2::AlertLevel::GREEN:      return kColGreen;
        case hw2::AlertLevel::AMBER:      return kColAmber;
        case hw2::AlertLevel::RED:        return kColRed;
        case hw2::AlertLevel::UNRELIABLE: return kColUnrelBg;  // NEVER green!
    }
    return kColUnrelBg;
}

void UiManager::drawStripedRect(int16_t x, int16_t y, int16_t w, int16_t h,
                                uint16_t bg_col, uint16_t stripe_col, uint16_t border_col) {
    tft_.fillRect(x, y, w, h, bg_col);
    // Diagonal 45-deg hatch pattern inside rectangle for unmistakable UNRELIABLE visual distinction
    for (int16_t offset = -h; offset < w; offset += 8) {
        int16_t x0 = x + offset;
        int16_t y0 = y + h - 1;
        int16_t x1 = x + offset + h - 1;
        int16_t y1 = y;
        if (x0 < x) { y0 -= (x - x0); x0 = x; }
        if (x1 >= x + w) { y1 += (x1 - (x + w - 1)); x1 = x + w - 1; }
        if (x0 <= x1 && y0 >= y && y1 < y + h) {
            tft_.drawLine(x0, y0, x1, y1, stripe_col);
        }
    }
    tft_.drawRect(x, y, w, h, border_col);
}

void UiManager::drawStatusBadge(int16_t x, int16_t y, int16_t w, int16_t h,
                                hw2::AlertLevel lvl, const char* label, bool monitoring) {
    if (!monitoring || lvl == hw2::AlertLevel::UNRELIABLE) {
        drawStripedRect(x, y, w, h, kColUnrelBg, kColUnrelStripe, kColTextMuted);
        tft_.setTextColor(kColText);
    } else {
        const uint16_t fill = alertColor(lvl, true);
        tft_.fillRoundRect(x, y, w, h, 3, fill);
        tft_.setTextColor((lvl == hw2::AlertLevel::AMBER) ? kColBg : kColText);
    }
    tft_.setTextDatum(MC_DATUM);
    tft_.drawString(label, x + w / 2, y + h / 2, 1);
    tft_.setTextDatum(TL_DATUM);
}

void UiManager::drawButton(int16_t x, int16_t y, int16_t w, int16_t h,
                           uint16_t fill_col, uint16_t border_col, uint16_t text_col,
                           const char* label, uint8_t font) {
    tft_.fillRoundRect(x, y, w, h, 4, fill_col);
    tft_.drawRoundRect(x, y, w, h, 4, border_col);
    tft_.setTextColor(text_col);
    tft_.setTextDatum(MC_DATUM);
    tft_.drawString(label, x + w / 2, y + h / 2, font);
    tft_.setTextDatum(TL_DATUM);
}

void UiManager::drawIconHeart(int16_t x, int16_t y, uint16_t col) {
    tft_.fillCircle(x + 3, y + 4, 3, col);
    tft_.fillCircle(x + 9, y + 4, 3, col);
    tft_.fillTriangle(x, y + 5, x + 12, y + 5, x + 6, y + 12, col);
}

void UiManager::drawIconLungs(int16_t x, int16_t y, uint16_t col) {
    // Trachea & bronchi
    tft_.drawFastVLine(x + 6, y, 5, col);
    tft_.drawLine(x + 6, y + 4, x + 3, y + 7, col);
    tft_.drawLine(x + 6, y + 4, x + 9, y + 7, col);
    // Left and right pleural lobes
    tft_.fillRoundRect(x, y + 4, 5, 8, 2, col);
    tft_.fillRoundRect(x + 8, y + 4, 5, 8, 2, col);
}

void UiManager::drawIconThermometer(int16_t x, int16_t y, uint16_t col) {
    tft_.drawRoundRect(x + 4, y, 4, 9, 1, col);
    tft_.fillCircle(x + 5, y + 10, 3, col);
    tft_.drawFastVLine(x + 5, y + 4, 5, col);
    tft_.drawFastHLine(x + 9, y + 2, 2, kColTextMuted);
    tft_.drawFastHLine(x + 9, y + 5, 2, kColTextMuted);
}

void UiManager::drawIconCompass(int16_t x, int16_t y, uint16_t col) {
    tft_.drawCircle(x + 6, y + 6, 6, col);
    tft_.fillTriangle(x + 6, y + 1, x + 4, y + 6, x + 8, y + 6, kColCyan);
    tft_.fillTriangle(x + 6, y + 11, x + 4, y + 6, x + 8, y + 6, kColTextMuted);
}

void UiManager::drawIconBattery(int16_t x, int16_t y, uint8_t pct, bool charging, bool valid) {
    const uint16_t frame_col = valid ? kColText : kColTextMuted;
    tft_.drawRect(x, y + 2, 16, 9, frame_col);
    tft_.fillRect(x + 16, y + 4, 2, 5, frame_col);
    if (!valid) {
        tft_.drawLine(x + 2, y + 3, x + 13, y + 9, kColUnrelStripe);
        return;
    }
    const uint16_t bar_col = charging ? kColCyan : (pct <= 20 ? kColRed : (pct <= 35 ? kColAmber : kColGreen));
    const int16_t fill_w = static_cast<int16_t>((static_cast<int>(pct) * 12) / 100);
    if (fill_w > 0) {
        tft_.fillRect(x + 2, y + 4, fill_w, 5, bar_col);
    }
    if (charging) {
        tft_.drawLine(x + 9, y + 2, x + 6, y + 6, kColText);
        tft_.drawLine(x + 6, y + 6, x + 10, y + 6, kColText);
        tft_.drawLine(x + 10, y + 6, x + 7, y + 10, kColText);
    }
}

void UiManager::drawIconAntenna(int16_t x, int16_t y, bool wifi_ok, bool mqtt_ok, int32_t rssi) {
    const uint16_t col = mqtt_ok ? kColCyan : (wifi_ok ? kColAmber : kColUnrelStripe);
    // Signal bars (4 ascending bars)
    const int bars = !wifi_ok ? 0 : (rssi > -60 ? 4 : (rssi > -72 ? 3 : (rssi > -82 ? 2 : 1)));
    for (int i = 0; i < 4; ++i) {
        const int16_t bh = static_cast<int16_t>(3 + i * 2);
        const uint16_t bc = (i < bars) ? col : kColBorder;
        tft_.fillRect(x + i * 3, y + 11 - bh, 2, bh, bc);
    }
    if (!wifi_ok) {
        tft_.drawLine(x, y + 2, x + 10, y + 10, kColRed);
    }
}

void UiManager::drawIconClock(int16_t x, int16_t y, uint16_t col) {
    tft_.drawCircle(x + 5, y + 5, 5, col);
    tft_.drawFastVLine(x + 5, y + 2, 4, col);
    tft_.drawFastHLine(x + 5, y + 5, 3, col);
}

// ============================================================================
// Header, Footer & Modal Fall Overlay
// ============================================================================

void UiManager::renderHeader(const Snapshot& snap, bool full) {
    char hhmm[12];
    formatLocalHhMm(snap.now_epoch_s, snap.tz_offset_min, snap.time_src, hhmm, sizeof(hhmm));

    uint32_t h = 2166136261U;
    h = fnv1aMix(h, static_cast<uint32_t>(snap.alerts.overall));
    h = fnv1aMix(h, snap.monitoring ? 1U : 0U);
    h = fnv1aStr(h, snap.astronaut_id);
    h = fnv1aStr(h, hhmm);
    h = fnv1aMix(h, snap.battery.pct);
    h = fnv1aMix(h, snap.battery.valid ? 1U : 0U);
    h = fnv1aMix(h, snap.link.wifi_connected ? 1U : 0U);
    h = fnv1aMix(h, snap.link.mqtt_connected ? 1U : 0U);
    h = fnv1aMix(h, snap.link.ble_connected ? 1U : 0U);
    h = fnv1aMix(h, snap.unread_msgs);
    h = fnv1aMix(h, static_cast<uint32_t>(snap.due_reminders));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.sos_status));

    if (!full && h == prev_header_hash_) return;
    prev_header_hash_ = h;

    tft_.fillRect(0, 0, 320, 22, kColHeaderBg);
    tft_.drawFastHLine(0, 22, 320, kColBorder);

    // Overall status pill (left)
    const char* ov_lbl = !snap.monitoring ? "IDLE" :
                         (snap.alerts.overall == hw2::AlertLevel::UNRELIABLE ? "UNREL" :
                          hw2::toString(snap.alerts.overall));
    drawStatusBadge(3, 3, 44, 16, snap.alerts.overall, ov_lbl, snap.monitoring);

    // Astronaut ID / call-sign
    tft_.setTextColor(kColCyan, kColHeaderBg);
    const char* ast = snap.astronaut_id.empty() ? "UNASSIGNED" : snap.astronaut_id.c_str();
    tft_.drawString(ast, 52, 7, 1);

    // Due reminder / unread message alert indicator
    if (snap.due_reminders > 0 || snap.unread_msgs > 0) {
        char badge[12];
        std::snprintf(badge, sizeof(badge), "!%u",
                      static_cast<unsigned>(snap.due_reminders + snap.unread_msgs));
        tft_.fillRoundRect(118, 4, 24, 14, 2, kColAmber);
        tft_.setTextColor(kColBg);
        tft_.drawString(badge, 122, 7, 1);
    }

    // Antenna + link mode
    const bool any_wireless = snap.link.wifi_connected || snap.link.ble_connected;
    const int32_t eff_rssi  = snap.link.wifi_connected ? snap.link.rssi : (snap.link.ble_connected ? -52 : -100);
    drawIconAntenna(148, 5, any_wireless, snap.link.mqtt_connected || snap.link.ble_connected, eff_rssi);
    tft_.setTextColor(any_wireless ? kColCyan : kColTextMuted, kColHeaderBg);
    const char* link_tag = snap.link.mqtt_connected ? "MQ"
                         : (snap.link.wifi_connected ? "WF"
                         : (snap.link.ble_connected  ? "BT" : "--"));
    tft_.drawString(link_tag, 162, 7, 1);

    // Clock + local time
    drawIconClock(180, 5, (snap.time_src == hw2::TimeSource::NTP || snap.time_src == hw2::TimeSource::RTC)
                              ? kColCyan : kColAmber);
    tft_.setTextColor(kColText, kColHeaderBg);
    tft_.drawString(hhmm, 193, 7, 1);

    // Battery icon + %
    drawIconBattery(232, 5, snap.battery.pct, snap.battery.charging, snap.battery.valid);
    char bpct[8];
    if (snap.battery.valid) std::snprintf(bpct, sizeof(bpct), "%u%%", snap.battery.pct);
    else                    std::snprintf(bpct, sizeof(bpct), "USB");
    tft_.setTextColor(kColTextMuted, kColHeaderBg);
    tft_.drawString(bpct, 252, 7, 1);

    // Hot-corner SOS badge
    const bool sos_open = (snap.sos_status != hw2::SosStatus::NONE &&
                           snap.sos_status != hw2::SosStatus::RESOLVED);
    tft_.fillRoundRect(280, 3, 37, 16, 3, sos_open ? kColRed : 0x3800);
    tft_.drawRoundRect(280, 3, 37, 16, 3, kColRed);
    tft_.setTextColor(kColText);
    tft_.setTextDatum(MC_DATUM);
    tft_.drawString("SOS", 298, 11, 1);
    tft_.setTextDatum(TL_DATUM);
}

void UiManager::renderFooter(bool full) {
    if (!full) return;

    tft_.drawFastHLine(0, 214, 320, kColBorder);
    tft_.fillRect(0, 215, 320, 25, kColHeaderBg);

    drawButton(2, 217, 40, 21, kColCard, kColBorder, kColCyan, "<", 2);
    const uint8_t cur = current_page_.load();
    for (uint8_t i = 0; i < static_cast<uint8_t>(UiPage::COUNT); ++i) {
        const int16_t bx = static_cast<int16_t>(46 + i * 25);
        const bool sel   = (i == cur);
        tft_.fillRoundRect(bx, 217, 23, 21, 3, sel ? kColBlue : kColCard);
        if (sel) tft_.drawRoundRect(bx, 217, 23, 21, 3, kColCyan);
        tft_.setTextColor(sel ? kColText : kColTextMuted);
        tft_.setTextDatum(MC_DATUM);
        tft_.drawString(kPageShortNames[i], bx + 11, 227, 1);
    }
    tft_.setTextDatum(TL_DATUM);
    drawButton(278, 217, 40, 21, kColCard, kColBorder, kColCyan, ">", 2);
}

void UiManager::renderFallOverlay(const Snapshot& snap, bool full) {
    if (!full && snap.motion.fall_prompt_remaining_s == prev_fall_rem_s_) return;
    prev_fall_rem_s_ = snap.motion.fall_prompt_remaining_s;

    if (full) {
        tft_.fillRoundRect(8, 28, 304, 204, 8, 0x3000);
        tft_.drawRoundRect(8, 28, 304, 204, 8, kColRed);
        tft_.drawRoundRect(9, 29, 302, 202, 7, kColAmber);

        tft_.setTextDatum(MC_DATUM);
        tft_.setTextColor(kColAmber);
        tft_.drawString("FALL SUSPECTED — IMPACT + STILLNESS", 160, 48, 2);
        tft_.setTextColor(kColText);
        tft_.drawString("ARE YOU OK?", 160, 78, 4);

        drawButton(24, 152, 272, 64, kColGreen, kColCyan, kColText,
                   "I AM OK — TAP TO CANCEL", 2);
        tft_.setTextDatum(TL_DATUM);
    }

    // Partial redraw of 30s countdown bar & digits
    tft_.fillRect(30, 102, 260, 42, 0x3000);
    char cbuf[40];
    std::snprintf(cbuf, sizeof(cbuf), "RED ALERT IN %u s", snap.motion.fall_prompt_remaining_s);
    tft_.setTextDatum(MC_DATUM);
    tft_.setTextColor(kColRed);
    tft_.drawString(cbuf, 160, 115, 2);
    tft_.setTextDatum(TL_DATUM);

    const int16_t bar_w = static_cast<int16_t>((static_cast<int>(snap.motion.fall_prompt_remaining_s) * 240) / 30);
    tft_.drawRect(40, 130, 240, 10, kColBorder);
    tft_.fillRect(41, 131, std::max<int16_t>(0, std::min<int16_t>(238, bar_w)), 8, kColAmber);
}

// ============================================================================
// Page 1: HOME (START/STOP MONITORING + All 7 Sensor/Status Tiles)
// ============================================================================

void UiManager::renderPageHome(const Snapshot& snap, bool full) {
    uint32_t h = 2166136261U;
    h = fnv1aMix(h, snap.monitoring ? 1U : 0U);
    h = fnv1aMix(h, snap.session_samples);
    h = fnv1aMix(h, static_cast<uint32_t>(snap.ppg.hr_bpm.value_or(-1.0f) * 10));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.ppg.hr_quality));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.ppg.spo2_pct.value_or(-1.0f) * 10));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.ppg.spo2_quality));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.ppg.ir_dc));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.ppg.red_dc));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.temp.temp_c.value_or(-1.0f) * 100));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.temp.quality));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.alerts.hr.state));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.alerts.spo2.state));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.alerts.temp.state));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.motion.activity));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.motion.enmo_mg));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.motion.pitch_deg * 10.0f));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.motion.roll_deg * 10.0f));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.alerts.overall));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.alerts.hr.state));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.alerts.spo2.state));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.alerts.temp.state));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.link.outbox_depth));
    h = fnv1aMix(h, snap.unread_msgs);
    h = fnv1aMix(h, snap.battery.pct);
    h = fnv1aMix(h, snap.battery.valid ? 1U : 0U);
    h = fnv1aMix(h, snap.battery.charging ? 1U : 0U);
    h = fnv1aMix(h, snap.link.wifi_connected ? 1U : 0U);
    h = fnv1aMix(h, snap.link.mqtt_connected ? 1U : 0U);
    h = fnv1aMix(h, snap.link.ble_connected ? 1U : 0U);
    h = fnv1aMix(h, static_cast<uint32_t>(snap.due_reminders));

    if (!full) {
        if (h == prev_content_hash_) return;
        prev_content_hash_ = h;

        // Live values change once per second. Redraw only their small fields;
        // keep card backgrounds and borders still to prevent the whole page flashing.
        if (!home_dynamic_initialized_ || snap.monitoring != home_prev_monitoring_) {
            drawButton(6, 26, 210, 27,
                       snap.monitoring ? 0x4900 : 0x0290,
                       snap.monitoring ? kColAmber : kColCyan,
                       kColText,
                       snap.monitoring ? "STOP MONITORING" : "START MONITORING", 2);
        }
        tft_.fillRect(225, 29, 86, 20, kColCard);
        char sbuf[24];
        if (snap.monitoring) std::snprintf(sbuf, sizeof(sbuf), "LIVE %us", snap.session_samples);
        else                 std::snprintf(sbuf, sizeof(sbuf), "STANDBY");
        tft_.setTextColor(snap.monitoring ? kColCyan : kColTextMuted);
        tft_.setTextDatum(MC_DATUM);
        tft_.drawString(sbuf, 268, 39, 1);
        tft_.setTextDatum(TL_DATUM);

        auto updateVital = [&](int16_t x, int16_t y, const char* title, int icon_kind,
                               bool reliable, bool has_value, const char* val_str,
                               hw2::Quality q, hw2::AlertLevel state) {
            const uint16_t ic = reliable ? kColCyan : (has_value ? kColRed : kColTextMuted);
            tft_.fillRect(x + 20, y + 4, 76, 12, kColCard);
            tft_.setTextColor(kColTextMuted);
            tft_.drawString(title, x + 21, y + 5, 1);
            tft_.fillRect(x + 3, y + 3, 16, 14, kColCard);
            if (icon_kind == 0) drawIconHeart(x + 5, y + 4, has_value ? kColRed : kColTextMuted);
            else if (icon_kind == 1) drawIconLungs(x + 5, y + 4, ic);
            else drawIconThermometer(x + 5, y + 4, ic);
            tft_.fillRect(x + 4, y + 17, 92, 16, kColCard);
            tft_.setTextColor(reliable ? kColText : (has_value ? kColRed : kColTextMuted));
            tft_.drawString(has_value ? val_str : "--", x + 6, y + 18, 2);
            const char* badge = reliable ? hw2::toString(state) : shortQualityReason(q, snap.monitoring);
            drawStatusBadge(x + 6, y + 35, 88, 10,
                            reliable ? state : hw2::AlertLevel::UNRELIABLE,
                            badge, snap.monitoring && reliable);
        };

        char hr_s[16], sp_s[20], tp_s[16], ir_raw_s[16], red_raw_s[16];
        const bool hr_has_value = snap.monitoring && snap.ppg.hr_bpm.has_value();
        const bool sp_has_value = snap.monitoring && snap.ppg.spo2_pct.has_value();
        const bool tp_has_value = snap.monitoring && snap.temp.temp_c.has_value();
        const bool hr_ok = hr_has_value && snap.ppg.hr_quality == hw2::Quality::GOOD;
        const bool sp_ok = sp_has_value && snap.ppg.spo2_quality == hw2::Quality::GOOD;
        const bool tp_ok = tp_has_value && snap.temp.quality == hw2::Quality::GOOD;
        const bool ir_raw_available = snap.monitoring && snap.ppg.ir_dc > 0.0f;
        const bool red_raw_available = snap.monitoring && snap.ppg.red_dc > 0.0f;
        if (hr_has_value) std::snprintf(hr_s, sizeof(hr_s), "%.0f bpm", *snap.ppg.hr_bpm);
        else std::snprintf(hr_s, sizeof(hr_s), "%.0fk", snap.ppg.ir_dc / 1000.0f);
        if (sp_has_value) std::snprintf(sp_s, sizeof(sp_s), "%.0f%% unc", *snap.ppg.spo2_pct);
        else std::snprintf(sp_s, sizeof(sp_s), "%.0fk", snap.ppg.red_dc / 1000.0f);
        if (tp_has_value) std::snprintf(tp_s, sizeof(tp_s), "%.1f C", *snap.temp.temp_c);
        std::snprintf(ir_raw_s, sizeof(ir_raw_s), "%.0fk", snap.ppg.ir_dc / 1000.0f);
        std::snprintf(red_raw_s, sizeof(red_raw_s), "%.0fk", snap.ppg.red_dc / 1000.0f);
        updateVital(6, 58, hr_has_value ? "HR" : "IR DC", 0,
                    hr_ok, hr_has_value || ir_raw_available,
                    hr_has_value ? hr_s : ir_raw_s, snap.ppg.hr_quality, snap.alerts.hr.state);
        updateVital(110, 58, sp_has_value ? "SpO2" : "RED DC", 1,
                    sp_ok, sp_has_value || red_raw_available,
                    sp_has_value ? sp_s : red_raw_s, snap.ppg.spo2_quality, snap.alerts.spo2.state);
        updateVital(214, 58, "SKIN T", 2, tp_ok, tp_has_value,
                    tp_s, snap.temp.quality, snap.alerts.temp.state);

        const bool imu_ok = snap.sensors.mpu6050 == hw2::SensorHealth::OK;
        char direction[32], mbuf[48];
        formatTiltDirection(imu_ok, snap.motion.pitch_deg, snap.motion.roll_deg,
                            direction, sizeof(direction));
        tft_.fillRect(10, 127, 142, 29, kColCard);
        tft_.setTextColor(imu_ok ? kColText : kColTextMuted);
        tft_.drawString(imu_ok ? hw2::toString(snap.motion.activity) : "IMU OFFLINE", 12, 129, 2);
        if (imu_ok) {
            std::snprintf(mbuf, sizeof(mbuf), "%s P%+.0f R%+.0f", direction,
                          snap.motion.pitch_deg, snap.motion.roll_deg);
        } else {
            std::snprintf(mbuf, sizeof(mbuf), "No IMU data");
        }
        tft_.setTextColor(imu_ok ? kColCyan : kColTextMuted);
        tft_.drawString(mbuf, 12, 147, 1);

        drawStatusBadge(168, 128, 66, 14, snap.alerts.overall,
                        snap.monitoring ? hw2::toString(snap.alerts.overall) : "IDLE", snap.monitoring);
        char bbuf[20];
        if (snap.has_baseline) std::snprintf(bbuf, sizeof(bbuf), "BL v%u", snap.baseline.version);
        else                   std::snprintf(bbuf, sizeof(bbuf), "LEARNING");
        tft_.fillRect(238, 128, 72, 16, kColCard);
        tft_.setTextColor(kColText);
        tft_.drawString(bbuf, 240, 131, 1);

        tft_.fillRect(10, 182, 140, 15, kColCard);
        drawIconAntenna(12, 167, snap.link.wifi_connected, snap.link.mqtt_connected, snap.link.rssi);
        char lbuf[32];
        std::snprintf(lbuf, sizeof(lbuf), "%s  Q:%u  Msg:%u",
                      snap.link.mqtt_connected ? "MQTT" : (snap.link.wifi_connected ? "HTTP" : "OFF"),
                      static_cast<unsigned>(snap.link.outbox_depth),
                      static_cast<unsigned>(snap.unread_msgs));
        tft_.setTextColor(kColText);
        tft_.drawString(lbuf, 12, 185, 1);

        tft_.fillRect(166, 182, 144, 15, kColCard);
        drawIconBattery(168, 167, snap.battery.pct, snap.battery.charging, snap.battery.valid);
        char pbuf[32];
        if (snap.battery.valid) {
            std::snprintf(pbuf, sizeof(pbuf), "%u%% (%umV) Due:%u", snap.battery.pct,
                          snap.battery.mv, static_cast<unsigned>(snap.due_reminders));
        } else {
            std::snprintf(pbuf, sizeof(pbuf), "USB Bench  Due:%u", static_cast<unsigned>(snap.due_reminders));
        }
        tft_.setTextColor(snap.due_reminders > 0 ? kColAmber : kColText);
        tft_.drawString(pbuf, 168, 185, 1);
        home_dynamic_initialized_ = true;
        home_prev_monitoring_ = snap.monitoring;
        return;
    }
    prev_content_hash_ = h;

    // Top row: START / STOP MONITORING CTA + Session counter
    drawButton(6, 26, 210, 27,
               snap.monitoring ? 0x4900 : 0x0290,
               snap.monitoring ? kColAmber : kColCyan,
               kColText,
               snap.monitoring ? "STOP MONITORING" : "START MONITORING", 2);

    tft_.fillRoundRect(222, 26, 92, 27, 4, kColCard);
    tft_.drawRoundRect(222, 26, 92, 27, 4, kColBorder);
    char sbuf[24];
    if (snap.monitoring) std::snprintf(sbuf, sizeof(sbuf), "LIVE %us", snap.session_samples);
    else                 std::snprintf(sbuf, sizeof(sbuf), "STANDBY");
    tft_.setTextColor(snap.monitoring ? kColCyan : kColTextMuted);
    tft_.setTextDatum(MC_DATUM);
    tft_.drawString(sbuf, 268, 39, 1);
    tft_.setTextDatum(TL_DATUM);

    // Helper for top 3 physiological tiles (NEVER show fake numbers; show "--" + quality reason)
    auto drawVitalTile = [&](int16_t x, int16_t y, const char* title, int icon_kind,
                             bool reliable, bool has_value, const char* val_str,
                             hw2::Quality q, hw2::AlertLevel state) {
        tft_.fillRoundRect(x, y, 100, 48, 4, kColCard);
        tft_.drawRoundRect(x, y, 100, 48, 4, kColBorder);
        const uint16_t accent = icon_kind == 0 ? kColRed : (icon_kind == 1 ? kColCyan : kColViolet);
        tft_.drawFastHLine(x + 5, y + 1, 24, accent);
        const uint16_t ic = reliable ? kColCyan : (has_value ? kColRed : kColTextMuted);
        if (icon_kind == 0) drawIconHeart(x + 5, y + 4, has_value ? kColRed : kColTextMuted);
        else if (icon_kind == 1) drawIconLungs(x + 5, y + 4, ic);
        else drawIconThermometer(x + 5, y + 4, ic);

        tft_.setTextColor(kColTextMuted);
        tft_.drawString(title, x + 21, y + 5, 1);

        tft_.setTextColor(reliable ? kColText : (has_value ? kColRed : kColTextMuted));
        tft_.drawString(has_value ? val_str : "--", x + 6, y + 18, 2);

        const char* badge_txt = reliable ? hw2::toString(state) : shortQualityReason(q, snap.monitoring);
        drawStatusBadge(x + 6, y + 35, 88, 10,
                        reliable ? state : hw2::AlertLevel::UNRELIABLE,
                        badge_txt, snap.monitoring && reliable);
    };

    char hr_s[16], sp_s[20], tp_s[16];
    const bool hr_has_value = snap.monitoring && snap.ppg.hr_bpm.has_value();
    const bool sp_has_value = snap.monitoring && snap.ppg.spo2_pct.has_value();
    const bool tp_has_value = snap.monitoring && snap.temp.temp_c.has_value();
    const bool hr_ok = hr_has_value && snap.ppg.hr_quality == hw2::Quality::GOOD;
    const bool sp_ok = sp_has_value && snap.ppg.spo2_quality == hw2::Quality::GOOD;
    const bool tp_ok = tp_has_value && snap.temp.quality == hw2::Quality::GOOD;

    char ir_raw_s[16], red_raw_s[16];
    const bool ir_raw_available = snap.monitoring && snap.ppg.ir_dc > 0.0f;
    const bool red_raw_available = snap.monitoring && snap.ppg.red_dc > 0.0f;
    if (hr_has_value) std::snprintf(hr_s, sizeof(hr_s), "%.0f bpm", *snap.ppg.hr_bpm);
    else std::snprintf(hr_s, sizeof(hr_s), "%.0fk", snap.ppg.ir_dc / 1000.0f);
    if (sp_has_value) std::snprintf(sp_s, sizeof(sp_s), "%.0f%% unc", *snap.ppg.spo2_pct);
    else std::snprintf(sp_s, sizeof(sp_s), "%.0fk", snap.ppg.red_dc / 1000.0f);
    if (tp_has_value) std::snprintf(tp_s, sizeof(tp_s), "%.1f C", *snap.temp.temp_c);
    std::snprintf(ir_raw_s, sizeof(ir_raw_s), "%.0fk", snap.ppg.ir_dc / 1000.0f);
    std::snprintf(red_raw_s, sizeof(red_raw_s), "%.0fk", snap.ppg.red_dc / 1000.0f);

    // Tile 1: HR, Tile 2: SpO2, Tile 3: Wrist Skin Temp
    drawVitalTile(6, 58, hr_has_value ? "HR" : "IR DC", 0, hr_ok, hr_has_value || ir_raw_available,
                  hr_has_value ? hr_s : ir_raw_s, snap.ppg.hr_quality, snap.alerts.hr.state);
    drawVitalTile(110, 58, sp_has_value ? "SpO2" : "RED DC", 1, sp_ok, sp_has_value || red_raw_available,
                  sp_has_value ? sp_s : red_raw_s, snap.ppg.spo2_quality, snap.alerts.spo2.state);
    drawVitalTile(214, 58, "SKIN T", 2, tp_ok, tp_has_value, tp_s, snap.temp.quality, snap.alerts.temp.state);

    // Tile 4: Motion & Activity
    tft_.fillRoundRect(6, 110, 150, 48, 4, kColCard);
    tft_.drawRoundRect(6, 110, 150, 48, 4, kColBorder);
    drawIconCompass(12, 115, kColCyan);
    tft_.setTextColor(kColTextMuted);
    tft_.drawString("MOTION", 28, 116, 1);
    tft_.setTextColor(kColText);
    tft_.drawString(hw2::toString(snap.motion.activity), 12, 129, 2);
    char mbuf[24];
    std::snprintf(mbuf, sizeof(mbuf), "%.0f mg", snap.motion.enmo_mg);
    tft_.setTextColor(kColCyan);
    tft_.drawString(mbuf, 96, 133, 1);

    // Tile 5: Overall Health & Baseline Status
    tft_.fillRoundRect(162, 110, 152, 48, 4, kColCard);
    tft_.drawRoundRect(162, 110, 152, 48, 4, kColBorder);
    tft_.setTextColor(kColTextMuted);
    tft_.drawString("HEALTH / BASELINE", 168, 116, 1);
    drawStatusBadge(168, 128, 66, 14, snap.alerts.overall,
                    snap.monitoring ? hw2::toString(snap.alerts.overall) : "IDLE", snap.monitoring);
    char bbuf[20];
    if (snap.has_baseline) std::snprintf(bbuf, sizeof(bbuf), "BL v%u", snap.baseline.version);
    else                   std::snprintf(bbuf, sizeof(bbuf), "LEARNING");
    tft_.setTextColor(kColText);
    tft_.drawString(bbuf, 240, 131, 1);

    // Tile 6: Link, Outbox & Crew Messages
    tft_.fillRoundRect(6, 162, 150, 48, 4, kColCard);
    tft_.drawRoundRect(6, 162, 150, 48, 4, kColBorder);
    drawIconAntenna(12, 167, snap.link.wifi_connected, snap.link.mqtt_connected, snap.link.rssi);
    tft_.setTextColor(kColTextMuted);
    tft_.drawString("COMMS & OUTBOX", 28, 168, 1);
    char lbuf[32];
    std::snprintf(lbuf, sizeof(lbuf), "%s  Q:%u  Msg:%u",
                  snap.link.mqtt_connected ? "MQTT" : (snap.link.wifi_connected ? "HTTP" : "OFF"),
                  static_cast<unsigned>(snap.link.outbox_depth),
                  static_cast<unsigned>(snap.unread_msgs));
    tft_.setTextColor(kColText);
    tft_.drawString(lbuf, 12, 185, 1);

    // Tile 7: Power, RTC & Reminders
    tft_.fillRoundRect(162, 162, 152, 48, 4, kColCard);
    tft_.drawRoundRect(162, 162, 152, 48, 4, kColBorder);
    drawIconBattery(168, 167, snap.battery.pct, snap.battery.charging, snap.battery.valid);
    tft_.setTextColor(kColTextMuted);
    tft_.drawString("PWR / REMINDERS", 190, 168, 1);
    char pbuf[32];
    if (snap.battery.valid) {
        std::snprintf(pbuf, sizeof(pbuf), "%u%% (%umV) Due:%u",
                      snap.battery.pct, snap.battery.mv, static_cast<unsigned>(snap.due_reminders));
    } else {
        std::snprintf(pbuf, sizeof(pbuf), "USB Bench  Due:%u", static_cast<unsigned>(snap.due_reminders));
    }
    tft_.setTextColor(snap.due_reminders > 0 ? kColAmber : kColText);
    tft_.drawString(pbuf, 168, 185, 1);
    home_dynamic_initialized_ = true;
    home_prev_monitoring_ = snap.monitoring;
}

// ============================================================================
// Page 2: VITALS (Detailed HR, SpO2 UNCAL, Wrist Skin Temp, PI, 25 Hz Waveform)
// ============================================================================

void UiManager::renderPageVitals(const Snapshot& snap, bool full) {
    uint32_t h = 2166136261U;
    h = fnv1aMix(h, snap.monitoring ? 1U : 0U);
    h = fnv1aMix(h, static_cast<uint32_t>(snap.ppg.hr_bpm.value_or(-1.0f) * 10));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.ppg.hr_quality));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.ppg.spo2_pct.value_or(-1.0f) * 10));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.ppg.ir_dc));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.ppg.red_dc));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.ppg.pi_pct * 100.0f));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.temp.temp_c.value_or(-1.0f) * 100));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.temp.quality));

    const bool cards_dirty = full || (h != prev_content_hash_);
    prev_content_hash_ = h;

    if (cards_dirty) {
        auto drawCard = [&](int16_t x, const char* title, const char* sub, int icon,
                            bool valid, bool has_value, const char* num, hw2::Quality q,
                            const hw2::MetricEvalOutput& ev) {
            if (full) {
                tft_.fillRoundRect(x, 26, 100, 108, 4, kColCard);
                tft_.drawRoundRect(x, 26, 100, 108, 4, kColBorder);
            }
            tft_.fillRect(x + 3, 29, 17, 15, kColCard);
            if (icon == 0) drawIconHeart(x + 5, 31, has_value ? kColRed : kColTextMuted);
            else if (icon == 1) drawIconLungs(x + 5, 31, valid ? kColCyan : (has_value ? kColRed : kColTextMuted));
            else drawIconThermometer(x + 5, 31, valid ? kColAmber : (has_value ? kColRed : kColTextMuted));

            tft_.fillRect(x + 20, 29, 76, 23, kColCard);
            tft_.setTextColor(kColCyan);
            tft_.drawString(title, x + 21, 31, 1);
            tft_.setTextColor(kColTextMuted);
            tft_.drawString(sub, x + 21, 41, 1);

            tft_.fillRect(x + 4, 52, 92, 30, kColCard);
            tft_.setTextColor(valid ? kColText : (has_value ? kColRed : kColTextMuted));
            tft_.drawString(has_value ? num : "--", x + 6, 53, 4);

            char zbuf[24];
            if (valid && ev.z.has_value()) std::snprintf(zbuf, sizeof(zbuf), "z:%+.1f", *ev.z);
            else                           std::snprintf(zbuf, sizeof(zbuf), "q:%s", shortQualityReason(q, snap.monitoring));
            tft_.fillRect(x + 4, 83, 92, 13, kColCard);
            tft_.setTextColor(kColTextMuted);
            tft_.drawString(zbuf, x + 6, 84, 1);

            const char* st_txt = valid ? hw2::toString(ev.state) : shortQualityReason(q, snap.monitoring);
            drawStatusBadge(x + 6, 98, 88, 13,
                            valid ? ev.state : hw2::AlertLevel::UNRELIABLE,
                            st_txt, snap.monitoring && valid);
        };

        char hr_n[12], sp_n[12], tp_n[12];
        const bool hr_has_value = snap.monitoring && snap.ppg.hr_bpm.has_value();
        const bool sp_has_value = snap.monitoring && snap.ppg.spo2_pct.has_value();
        const bool tp_has_value = snap.monitoring && snap.temp.temp_c.has_value();
        const bool ir_raw_available = snap.monitoring && snap.ppg.ir_dc > 0.0f;
        const bool red_raw_available = snap.monitoring && snap.ppg.red_dc > 0.0f;
        const bool hr_ok = hr_has_value && snap.ppg.hr_quality == hw2::Quality::GOOD;
        const bool sp_ok = sp_has_value && snap.ppg.spo2_quality == hw2::Quality::GOOD;
        const bool tp_ok = tp_has_value && snap.temp.quality == hw2::Quality::GOOD;

        if (hr_has_value) std::snprintf(hr_n, sizeof(hr_n), "%.0f", *snap.ppg.hr_bpm);
        else std::snprintf(hr_n, sizeof(hr_n), "%.0fk", snap.ppg.ir_dc / 1000.0f);
        if (sp_has_value) std::snprintf(sp_n, sizeof(sp_n), "%.0f", *snap.ppg.spo2_pct);
        else std::snprintf(sp_n, sizeof(sp_n), "%.0fk", snap.ppg.red_dc / 1000.0f);
        if (tp_has_value) std::snprintf(tp_n, sizeof(tp_n), "%.1f", *snap.temp.temp_c);

        drawCard(6,   hr_has_value ? "HR" : "IR DC", "bpm/raw k", 0, hr_ok, hr_has_value || ir_raw_available, hr_n, snap.ppg.hr_quality, snap.alerts.hr);
        drawCard(110, sp_has_value ? "SpO2" : "RED DC", "%/raw k", 1, sp_ok, sp_has_value || red_raw_available, sp_n, snap.ppg.spo2_quality, snap.alerts.spo2);
        drawCard(214, "SKIN T", "degC WRIST", 2, tp_ok, tp_has_value, tp_n, snap.temp.quality,     snap.alerts.temp);
    }

    // Partial redraw of scrolling 25 Hz PPG IR waveform scope (x=6..314, y=138..210)
    const uint32_t waveform_now = millis();
    if (!full && waveform_now - last_vitals_waveform_draw_ms_ < 160) return;
    last_vitals_waveform_draw_ms_ = waveform_now;
    tft_.fillRect(7, 139, 306, 70, kColBg);
    tft_.drawRect(6, 138, 308, 72, kColBorder);

    char pibuf[48];
    std::snprintf(pibuf, sizeof(pibuf), "PPG IR 25Hz  PI:%.2f%%  DC:%.0fk",
                  snap.ppg.pi_pct, snap.ppg.ir_dc / 1000.0f);
    tft_.setTextColor(kColTextMuted);
    tft_.drawString(pibuf, 12, 142, 1);

    const bool ppg_good = snap.monitoring && (snap.ppg.hr_quality == hw2::Quality::GOOD ||
                                              snap.ppg.hr_quality == hw2::Quality::WARMUP);
    const uint16_t trace_col = (snap.monitoring && snap.ppg.hr_quality == hw2::Quality::GOOD)
                                   ? kColCyan : kColUnrelStripe;

    // Auto-scale waveform trace inside y = 154..206 (center = 180)
    int16_t max_abs = 80;
    for (int16_t v : snap.waveform) {
        max_abs = std::max<int16_t>(max_abs, static_cast<int16_t>(std::abs(v)));
    }
    int16_t prev_x = 12, prev_y = 180;
    for (size_t i = 0; i < AppState::kWaveformPoints; ++i) {
        const size_t idx = (snap.waveform_head + i) % AppState::kWaveformPoints;
        const int16_t v  = snap.monitoring ? snap.waveform[idx] : 0;
        const int16_t px = static_cast<int16_t>(12 + (i * 294) / AppState::kWaveformPoints);
        const int16_t py = static_cast<int16_t>(180 - (static_cast<int32_t>(v) * 23) / max_abs);
        if (i > 0) {
            tft_.drawLine(prev_x, prev_y, px, py, ppg_good ? trace_col : kColUnrelStripe);
        }
        prev_x = px;
        prev_y = py;
    }
}

// ============================================================================
// Page 3: MOTION (Activity, ENMO, Gyro, Pitch/Roll, Microgravity Ref Flag)
// ============================================================================

void UiManager::renderPageMotion(const Snapshot& snap, bool full) {
    uint32_t h = 2166136261U;
    h = fnv1aMix(h, static_cast<uint32_t>(snap.motion.activity));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.motion.enmo_mg * 10));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.motion.gyro_dps * 10));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.motion.gyro_x_dps * 10));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.motion.gyro_y_dps * 10));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.motion.gyro_z_dps * 10));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.motion.pitch_deg * 10));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.motion.roll_deg * 10));
    h = fnv1aMix(h, snap.motion.still_s);
    h = fnv1aMix(h, snap.motion.impact ? 1U : 0U);
    h = fnv1aMix(h, static_cast<uint32_t>(snap.sensors.mpu6050));
    h = fnv1aStr(h, snap.motion.orientation_ref ? snap.motion.orientation_ref : "none");

    if (!full && h == prev_content_hash_) return;
    prev_content_hash_ = h;

    const bool imu_ok = snap.sensors.mpu6050 == hw2::SensorHealth::OK;
    char direction[32];
    formatTiltDirection(imu_ok, snap.motion.pitch_deg, snap.motion.roll_deg,
                        direction, sizeof(direction));

    if (full) {
        tft_.fillRoundRect(6, 26, 156, 114, 4, kColCard);
        tft_.drawRoundRect(6, 26, 156, 114, 4, kColBorder);
        drawIconCompass(12, 31, kColCyan);
        tft_.setTextColor(kColCyan);
        tft_.drawString("MOTION / ACTIVITY", 28, 33, 1);

        tft_.fillRoundRect(168, 26, 146, 114, 4, kColCard);
        tft_.drawRoundRect(168, 26, 146, 114, 4, kColBorder);
        tft_.setTextColor(kColCyan);
        tft_.drawString("TILT / ATTITUDE", 176, 33, 1);

        tft_.fillRoundRect(6, 144, 308, 66, 4, kColCard);
        tft_.drawRoundRect(6, 144, 308, 66, 4, kColBorder);
        tft_.setTextColor(kColTextMuted);
        tft_.drawString("ORIENTATION REF:", 14, 153, 1);
        tft_.drawString("FALL DETECTOR:", 14, 172, 1);
        tft_.drawString("ROTATION X / Y / Z:", 14, 192, 1);
    }

    tft_.fillRect(11, 47, 147, 20, kColCard);
    tft_.setTextColor(imu_ok ? kColText : kColTextMuted);
    tft_.drawString(imu_ok ? hw2::toString(snap.motion.activity) : "IMU OFFLINE", 12, 49, 2);

    tft_.fillRect(11, 69, 147, 20, kColCard);
    tft_.setTextColor(imu_ok ? kColCyan : kColTextMuted);
    tft_.drawString(imu_ok ? direction : "Check SDA/SCL wiring", 12, 71, 2);

    char enmo[32], rot[32], still[32];
    if (imu_ok) {
        std::snprintf(enmo, sizeof(enmo), "Accel change: %.1f mg", snap.motion.enmo_mg);
        std::snprintf(rot, sizeof(rot), "Rotation: %.1f deg/s", snap.motion.gyro_dps);
        std::snprintf(still, sizeof(still), "Still: %us  Impact: %s", snap.motion.still_s,
                      snap.motion.impact ? "YES" : "NO");
    } else {
        std::snprintf(enmo, sizeof(enmo), "Accel change: --");
        std::snprintf(rot, sizeof(rot), "Rotation: -- deg/s");
        std::snprintf(still, sizeof(still), "Still: --  Impact: --");
    }
    tft_.fillRect(11, 90, 147, 14, kColCard);
    tft_.setTextColor(kColTextMuted);
    tft_.drawString(enmo, 12, 91, 1);
    tft_.fillRect(11, 105, 147, 14, kColCard);
    tft_.drawString(rot, 12, 106, 1);
    tft_.fillRect(11, 120, 147, 14, kColCard);
    tft_.setTextColor(snap.motion.impact ? kColAmber : kColTextMuted);
    tft_.drawString(still, 12, 121, 1);

    // Repaint only the small horizon area and value rows as the 1 Hz samples arrive.
    const int16_t cx = 241, cy = 76, r = 26;
    tft_.fillCircle(cx, cy, r - 1, kColCard);
    tft_.drawCircle(cx, cy, r, kColBorder);
    if (imu_ok) {
        const float roll_rad = snap.motion.roll_deg * 0.0174533f;
        const int16_t p_off = std::max<int16_t>(-16, std::min<int16_t>(16,
            static_cast<int16_t>(snap.motion.pitch_deg / 3.0f)));
        const int16_t dx = static_cast<int16_t>(std::cos(roll_rad) * 20.0f);
        const int16_t dy = static_cast<int16_t>(std::sin(roll_rad) * 20.0f);
        tft_.drawLine(cx - dx, cy + p_off - dy, cx + dx, cy + p_off + dy, kColCyan);
        tft_.fillCircle(cx, cy, 2, kColAmber);
    } else {
        tft_.setTextColor(kColTextMuted);
        tft_.setTextDatum(MC_DATUM);
        tft_.drawString("OFFLINE", cx, cy, 1);
        tft_.setTextDatum(TL_DATUM);
    }

    char pr[40], dir_line[48];
    if (imu_ok) std::snprintf(pr, sizeof(pr), "P:%+5.1f  R:%+5.1f deg", snap.motion.pitch_deg, snap.motion.roll_deg);
    else        std::snprintf(pr, sizeof(pr), "P:--       R:--");
    std::snprintf(dir_line, sizeof(dir_line), "TILT: %s", direction);
    tft_.fillRect(174, 106, 134, 15, kColCard);
    tft_.setTextColor(imu_ok ? kColText : kColTextMuted);
    tft_.drawString(pr, 176, 107, 1);
    tft_.fillRect(174, 122, 134, 14, kColCard);
    tft_.setTextColor(imu_ok ? kColCyan : kColTextMuted);
    tft_.drawString(dir_line, 176, 123, 1);

    const bool grav_ok = imu_ok && snap.motion.orientation_ref &&
                         std::strcmp(snap.motion.orientation_ref, "gravity") == 0;
    tft_.fillRect(116, 151, 190, 15, kColCard);
    tft_.setTextColor(imu_ok ? (grav_ok ? kColGreen : kColAmber) : kColRed);
    tft_.drawString(!imu_ok ? "IMU OFFLINE" :
                    (grav_ok ? "GRAVITY REFERENCED" : "GYRO RELATIVE"), 118, 153, 1);

    tft_.fillRect(116, 170, 190, 15, kColCard);
    tft_.setTextColor(snap.motion.fall_state == hw2::FallDetectState::IDLE ? kColCyan : kColAmber);
    tft_.drawString(imu_ok ? shortFallState(snap.motion.fall_state) : "IMU OFFLINE", 118, 172, 1);

    char axes[56];
    if (imu_ok) {
        std::snprintf(axes, sizeof(axes), "X:%+.1f  Y:%+.1f  Z:%+.1f deg/s",
                      snap.motion.gyro_x_dps, snap.motion.gyro_y_dps, snap.motion.gyro_z_dps);
    } else {
        std::snprintf(axes, sizeof(axes), "--");
    }
    tft_.fillRect(116, 189, 190, 15, kColCard);
    tft_.setTextColor(imu_ok ? kColTextMuted : kColRed);
    tft_.drawString(axes, 118, 192, 1);
}

// ============================================================================
// Page 4: HEALTH STATUS (Overall Level, Per-Metric Episodes, Personal Baseline)
// ============================================================================

void UiManager::renderPageHealth(const Snapshot& snap, bool full) {
    uint32_t h = 2166136261U;
    h = fnv1aMix(h, snap.monitoring ? 1U : 0U);
    h = fnv1aMix(h, static_cast<uint32_t>(snap.alerts.overall));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.alerts.hr.state));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.alerts.spo2.state));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.alerts.temp.state));
    h = fnv1aMix(h, snap.baseline.version);

    if (!full && h == prev_content_hash_) return;
    prev_content_hash_ = h;

    // Overall banner
    const char* ov_txt = !snap.monitoring ? "MONITORING STOPPED" :
                         (snap.alerts.overall == hw2::AlertLevel::UNRELIABLE
                              ? "OVERALL: UNRELIABLE (QUALITY GATED)"
                              : (snap.alerts.overall == hw2::AlertLevel::RED ? "OVERALL: RED WARNING" :
                                 (snap.alerts.overall == hw2::AlertLevel::AMBER ? "OVERALL: AMBER CAUTION" :
                                  "OVERALL: GREEN NOMINAL")));
    drawStatusBadge(6, 26, 308, 24, snap.alerts.overall, ov_txt, snap.monitoring);

    // Per-metric episode rows
    tft_.fillRoundRect(6, 54, 308, 92, 4, kColCard);
    tft_.drawRoundRect(6, 54, 308, 92, 4, kColBorder);
    tft_.setTextColor(kColTextMuted);
    tft_.drawString("METRIC   STATE      HELD     Z-SCORE   REASON", 12, 60, 1);

    auto drawRow = [&](int16_t y, const char* name, const hw2::MetricEvalOutput& m) {
        tft_.setTextColor(kColText);
        tft_.drawString(name, 12, y + 3, 1);
        drawStatusBadge(62, y, 56, 14, m.state,
                        snap.monitoring ? hw2::toString(m.state) : "IDLE", snap.monitoring);
        tft_.setTextColor(kColTextMuted);
        tft_.drawString(hw2::toString(m.held_level), 126, y + 3, 1);

        char zbuf[16];
        if (m.z.has_value() && snap.monitoring) std::snprintf(zbuf, sizeof(zbuf), "%+.2f", *m.z);
        else                                    std::snprintf(zbuf, sizeof(zbuf), "--");
        tft_.setTextColor(kColCyan);
        tft_.drawString(zbuf, 180, y + 3, 1);

        const char* rsn = m.degraded_active ? "DEGRADED!" : shortQualityReason(m.reason_q, snap.monitoring);
        tft_.setTextColor(m.degraded_active ? kColAmber : kColTextMuted);
        tft_.drawString(rsn, 236, y + 3, 1);
    };

    drawRow(76,  "HR",     snap.alerts.hr);
    drawRow(98,  "SpO2",   snap.alerts.spo2);
    drawRow(120, "SKIN T", snap.alerts.temp);

    // Personal baseline summary card
    tft_.fillRoundRect(6, 150, 308, 60, 4, kColCard);
    tft_.drawRoundRect(6, 150, 308, 60, 4, kColBorder);
    char b1[56], b2[56];
    if (snap.has_baseline) {
        std::snprintf(b1, sizeof(b1), "BASELINE v%u  [%s]  CONF: %.0f%%",
                      snap.baseline.version, snap.baseline.status.c_str(),
                      snap.baseline.confidence * 100.0);
        const double hrc = snap.baseline.hr.rest ? snap.baseline.hr.rest->center : 0.0;
        const double spc = snap.baseline.spo2.rest ? snap.baseline.spo2.rest->center : 0.0;
        const double tpc = snap.baseline.temp.rest ? snap.baseline.temp.rest->center : 0.0;
        std::snprintf(b2, sizeof(b2), "Rest Medians -> HR:%.0f  SpO2:%.1f%%  Skin:%.1fC", hrc, spc, tpc);
    } else {
        std::snprintf(b1, sizeof(b1), "BASELINE: LEARNING (NO APPROVED VERSION)");
        std::snprintf(b2, sizeof(b2), "Active Rules: Engineering Safety-Net Limits Only");
    }
    tft_.setTextColor(kColCyan);
    tft_.drawString(b1, 12, 160, 1);
    tft_.setTextColor(kColTextMuted);
    tft_.drawString(b2, 12, 182, 1);
}

// ============================================================================
// Page 5: REMINDERS (Offline RTC List, Complete, Snooze, Dismiss, +Preset)
// ============================================================================

void UiManager::renderPageReminders(const Snapshot& snap, bool full) {
    const auto visible = activeReminderIndices(snap.reminders);
    if (!visible.empty()) {
        reminder_sel_idx_ = std::max(0, std::min(reminder_sel_idx_, static_cast<int>(visible.size()) - 1));
    } else {
        reminder_sel_idx_ = 0;
    }

    uint32_t h = 2166136261U;
    h = fnv1aMix(h, static_cast<uint32_t>(visible.size()));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.due_reminders));
    h = fnv1aMix(h, static_cast<uint32_t>(reminder_sel_idx_));
    h = fnv1aMix(h, reminder_compose_open_ ? 1U : 0U);
    h = fnv1aMix(h, reminder_compose_keyboard_ ? 1U : 0U);
    h = fnv1aMix(h, reminder_time_entry_open_ ? 1U : 0U);
    h = fnv1aMix(h, reminder_time_invalid_ ? 1U : 0U);
    h = fnv1aMix(h, reminder_category_index_);
    h = fnv1aMix(h, reminder_offset_index_);
    h = fnv1aStr(h, reminder_title_buffer_);
    h = fnv1aStr(h, reminder_time_buffer_);
    for (const auto& r : snap.reminders) {
        h = fnv1aStr(h, r.reminder_id);
        h = fnv1aMix(h, static_cast<uint32_t>(r.status));
    }

    if (!full && h == prev_content_hash_) return;
    prev_content_hash_ = h;

    tft_.fillRect(4, 25, 312, 187, kColBg);

    if (reminder_compose_open_) {
        if (reminder_time_entry_open_) {
            tft_.setTextColor(kColCyan);
            tft_.drawString("ENTER TIME (24 HOUR)", 8, 32, 2);
            drawButton(260, 26, 54, 26, kColCard, kColBorder, kColAmber, "BACK", 1);
            std::string shown = "HH:MM";
            for (size_t i = 0; i < reminder_time_buffer_.size() && i < 4; ++i) {
                const size_t display_idx = i < 2 ? i : i + 1;
                shown[display_idx] = reminder_time_buffer_[i];
            }
            tft_.setTextColor(reminder_time_invalid_ ? kColRed : kColText);
            tft_.setTextDatum(MC_DATUM);
            tft_.drawString(shown.c_str(), 160, 49, 2);
            tft_.setTextDatum(TL_DATUM);
            static constexpr const char* kRows[3] = {"123", "456", "789"};
            for (int row = 0; row < 3; ++row) {
                for (int col = 0; col < 3; ++col) {
                    char key[2] = {kRows[row][col], '\0'};
                    drawButton(70 + col * 60, 57 + row * 31, 52, 28,
                               kColCard, kColBorder, kColText, key, 2);
                }
            }
            drawButton(130, 150, 52, 28, kColCard, kColBorder, kColText, "0", 2);
            drawButton(6, 183, 98, 27, kColCard, kColAmber, kColAmber, "CLEAR", 1);
            drawButton(110, 183, 98, 27, kColCard, kColBorder, kColText, "BACKSPACE", 1);
            drawButton(214, 183, 100, 27, kColBlue, kColCyan, kColText, "DONE", 1);
            return;
        }
        if (reminder_compose_keyboard_) {
            tft_.fillRoundRect(6, 26, 250, 26, 4, kColCard);
            tft_.drawRoundRect(6, 26, 250, 26, 4, kColCyan);
            std::string disp = reminder_title_buffer_;
            if (disp.size() > 36) disp = disp.substr(disp.size() - 36);
            disp.push_back('_');
            tft_.setTextColor(kColText);
            tft_.drawString(disp.c_str(), 12, 35, 1);
            drawButton(260, 26, 54, 26, kColCard, kColBorder, kColAmber, "BACK", 1);
            static constexpr const char* kRows[3] = {
                "QWERTYUIOP", "ASDFGHJKL?", "ZXCVBNM.,'"
            };
            for (int r = 0; r < 3; ++r) {
                for (int c = 0; c < 10; ++c) {
                    char key_s[2] = {kRows[r][c], '\0'};
                    drawButton(5 + c * 31, 55 + r * 39, 29, 36,
                               kColCard, kColBorder, kColText, key_s, 2);
                }
            }
            drawButton(6, 176, 50, 33, kColCard, kColAmber, kColAmber, "CLR", 1);
            drawButton(60, 176, 116, 33, kColCard, kColBorder, kColText, "SPACE", 2);
            drawButton(180, 176, 64, 33, kColCard, kColBorder, kColCyan, "BKSP", 1);
            drawButton(248, 176, 66, 33, kColBlue, kColCyan, kColText, "DONE", 2);
            return;
        }

        tft_.setTextColor(kColCyan);
        tft_.drawString("NEW REMINDER", 8, 32, 2);
        drawButton(258, 26, 56, 24, kColCard, kColBorder, kColAmber, "CANCEL", 1);
        tft_.fillRoundRect(6, 54, 308, 34, 4, kColCard);
        tft_.drawRoundRect(6, 54, 308, 34, 4, kColCyan);
        tft_.setTextColor(kColText);
        std::string title = reminder_title_buffer_.empty() ? "Tap here to enter reminder name" : reminder_title_buffer_;
        if (title.size() > 34) title = title.substr(0, 34);
        tft_.drawString(title.c_str(), 12, 66, 2);
        drawButton(6, 94, 148, 45, kColCard, kColBorder, kColCyan,
                   (std::string("CATEGORY: ") + hw2::toString(kCustomReminderCats[reminder_category_index_ % 7])).c_str(), 1);
        std::string due_label;
        if (reminder_offset_index_ == 5) {
            std::string shown = "HH:MM";
            for (size_t i = 0; i < reminder_time_buffer_.size() && i < 4; ++i) {
                const size_t display_idx = i < 2 ? i : i + 1;
                shown[display_idx] = reminder_time_buffer_[i];
            }
            due_label = "TIME: " + shown;
        } else {
            due_label = std::string("DUE IN: ") + kCustomReminderOffsetLabels[reminder_offset_index_ % 5];
        }
        drawButton(162, 94, 152, 45, kColCard, kColBorder, kColAmber, due_label.c_str(), 1);
        tft_.setTextColor(kColTextMuted);
        tft_.drawString("Tap a field to change it", 12, 151, 1);
        drawButton(6, 178, 98, 31, kColCard, kColBorder, kColTextMuted, "CANCEL", 1);
        drawButton(110, 178, 204, 31, kColBlue, kColCyan, kColText, "SAVE REMINDER", 2);
        return;
    }

    char hdr[40];
    std::snprintf(hdr, sizeof(hdr), "REMINDERS (%u)  DUE: %u",
                  static_cast<unsigned>(visible.size()),
                  static_cast<unsigned>(snap.due_reminders));
    tft_.setTextColor(snap.due_reminders > 0 ? kColAmber : kColCyan);
    tft_.drawString(hdr, 8, 32, 2);

    drawButton(196, 26, 58, 24, kColBlue, kColCyan, kColText, "PRESET", 1);
    drawButton(256, 26, 58, 24, kColBlue, kColCyan, kColText, "CUSTOM", 1);

    if (visible.empty()) {
        tft_.fillRoundRect(6, 54, 308, 118, 4, kColCard);
        tft_.drawRoundRect(6, 54, 308, 118, 4, kColBorder);
        tft_.setTextColor(kColTextMuted);
        tft_.setTextDatum(MC_DATUM);
        tft_.drawString("No active reminders. Tap PRESET or CUSTOM.", 160, 112, 2);
        tft_.setTextDatum(TL_DATUM);
    } else {
        const int page_start = (reminder_sel_idx_ / 3) * 3;
        for (int row = 0; row < 3; ++row) {
            const int visible_idx = page_start + row;
            if (visible_idx >= static_cast<int>(visible.size())) break;
            const int idx = static_cast<int>(visible[visible_idx]);
            const auto& item = snap.reminders[idx];
            const bool sel   = (visible_idx == reminder_sel_idx_);
            const int16_t ry = static_cast<int16_t>(54 + row * 40);

            tft_.fillRoundRect(6, ry, 268, 37, 4, sel ? kColCardSel : kColCard);
            tft_.drawRoundRect(6, ry, 268, 37, 4,
                               item.status == hw2::ReminderStatus::DUE ? kColAmber : (sel ? kColCyan : kColBorder));

            char due_hm[12];
            formatLocalHhMm(item.due_epoch_s, snap.tz_offset_min, snap.time_src, due_hm, sizeof(due_hm));
            std::string title_clip = item.title.substr(0, 24);
            tft_.setTextColor(kColText);
            tft_.drawString(title_clip.c_str(), 12, ry + 5, 2);

            char meta[48];
            std::snprintf(meta, sizeof(meta), "%s | %s | %s",
                          due_hm, hw2::toString(item.category), hw2::toString(item.status));
            tft_.setTextColor(item.status == hw2::ReminderStatus::DUE ? kColAmber : kColTextMuted);
            tft_.drawString(meta, 12, ry + 23, 1);
        }

        drawButton(280, 54,  34, 56, kColCard, kColBorder, kColCyan, "UP", 1);
        drawButton(280, 116, 34, 56, kColCard, kColBorder, kColCyan, "DN", 1);
    }

    drawButton(6,   178, 98, 31, 0x0328, kColGreen, kColText, "COMPLETE", 1);
    drawButton(110, 178, 98, 31, 0x4200, kColAmber, kColText, "SNOOZE 10m", 1);
    drawButton(214, 178, 100, 31, kColCard, kColBorder, kColRed, "DELETE", 1);
}

// ============================================================================
// Page 6: AI ASSISTANT (Text Input, History, 75s Timeout)
// ============================================================================

void UiManager::renderPageAssistant(const Snapshot& snap, bool full) {
    uint32_t h = 2166136261U;
    h = fnv1aMix(h, kb_open_ ? 1U : 0U);
    h = fnv1aStr(h, kb_buffer_);
    h = fnv1aMix(h, snap.assistant_pending ? 1U : 0U);
    h = fnv1aMix(h, snap.pending_elapsed_s);
    h = fnv1aStr(h, snap.latest_turn.request_id);
    h = fnv1aMix(h, static_cast<uint32_t>(assistant_scroll_line_));

    if (!full && h == prev_content_hash_) return;
    prev_content_hash_ = h;

    tft_.fillRect(4, 24, 312, 189, kColBg);

    if (kb_open_) {
        // Input box + Close button
        tft_.fillRoundRect(6, 26, 250, 26, 4, kColCard);
        tft_.drawRoundRect(6, 26, 250, 26, 4, kColCyan);
        std::string disp = kb_buffer_;
        if (disp.size() > 36) disp = disp.substr(disp.size() - 36);
        disp.push_back('_');
        tft_.setTextColor(kColText);
        tft_.drawString(disp.c_str(), 12, 35, 1);

        drawButton(260, 26, 54, 26, kColCard, kColBorder, kColAmber, "BACK", 1);

        // 3x10 QWERTY touch grid
        static constexpr const char* kRows[3] = {
            "QWERTYUIOP",
            "ASDFGHJKL?",
            "ZXCVBNM.,'"
        };
        for (int r = 0; r < 3; ++r) {
            for (int c = 0; c < 10; ++c) {
                char key_s[2] = {kRows[r][c], '\0'};
                const int16_t kx = static_cast<int16_t>(5 + c * 31);
                const int16_t ky = static_cast<int16_t>(55 + r * 39);
                drawButton(kx, ky, 29, 36, kColCard, kColBorder, kColText, key_s, 2);
            }
        }

        // Bottom row: CLR | SPACE | BKSP | SEND
        drawButton(6,   176, 50,  33, kColCard, kColAmber,  kColAmber, "CLR",   1);
        drawButton(60,  176, 116, 33, kColCard, kColBorder, kColText,  "SPACE", 2);
        drawButton(180, 176, 64,  33, kColCard, kColBorder, kColCyan,  "BKSP",  1);
        drawButton(248, 176, 66,  33, kColBlue, kColCyan,   kColText,  "SEND",  2);
        return;
    }

    // Conversation Mode
    tft_.fillRoundRect(6, 26, 276, 146, 4, kColCard);
    tft_.drawRoundRect(6, 26, 276, 146, 4, kColBorder);

    // Assistant status header
    char st_line[52];
    if (snap.assistant_pending) {
        std::snprintf(st_line, sizeof(st_line), "AI THINKING... %us / 75s", snap.pending_elapsed_s);
    } else {
        std::snprintf(st_line, sizeof(st_line), "AI [%s]",
                      snap.has_turn ? snap.latest_turn.intent.c_str() : "READY");
    }
    tft_.setTextColor(snap.assistant_pending ? kColAmber : kColCyan);
    tft_.drawString(st_line, 12, 32, 1);

    if (snap.assistant_pending) {
        std::string qclip = "Q: " + snap.pending_q.substr(0, 38);
        tft_.setTextColor(kColText);
        tft_.drawString(qclip.c_str(), 12, 52, 1);
        tft_.setTextColor(kColTextMuted);
        tft_.drawString("Querying local base RAG + sensor context...", 12, 74, 1);
    } else if (!snap.has_turn) {
        tft_.setTextColor(kColTextMuted);
        tft_.drawString("Ask the assistant with a text question.", 12, 64, 1);
        tft_.drawString("Research advisory only — not medical.", 12, 82, 1);
    } else {
        std::string qline = "Q: " + snap.latest_turn.question.substr(0, 40);
        tft_.setTextColor(kColCyan);
        tft_.drawString(qline.c_str(), 12, 46, 1);

        const std::string& body = !snap.latest_turn.error.empty()
                                      ? ("ERR: " + snap.latest_turn.error)
                                      : snap.latest_turn.answer;
        auto lines = wrapTextLines(body, 42);
        if (!snap.latest_turn.sources.empty()) {
            const auto& c0 = snap.latest_turn.sources[0];
            lines.push_back("[" + std::to_string(c0.n) + "] " + c0.title.substr(0, 30));
        }

        const int max_scroll = std::max(0, static_cast<int>(lines.size()) - 7);
        assistant_scroll_line_ = std::min(assistant_scroll_line_, max_scroll);

        tft_.setTextColor(!snap.latest_turn.error.empty() ? kColRed : kColText);
        for (int i = 0; i < 7; ++i) {
            const int lidx = assistant_scroll_line_ + i;
            if (lidx >= static_cast<int>(lines.size())) break;
            tft_.drawString(lines[lidx].c_str(), 12, 62 + i * 14, 1);
        }
    }

    drawButton(286, 26,  28, 70, kColCard, kColBorder, kColCyan, "UP", 1);
    drawButton(286, 102, 28, 70, kColCard, kColBorder, kColCyan, "DN", 1);

    // Text-only entry while voice support is deferred.
    drawButton(6, 176, 308, 33, kColBlue, kColCyan, kColText, "TYPE QUESTION", 2);
}

// ============================================================================
// Page 7: COMMUNICATION (Crew Messages + Wi-Fi/MQTT/Outbox Telemetry)
// ============================================================================

void UiManager::renderPageComms(const Snapshot& snap, bool full) {
    if (!snap.crew_msgs.empty()) {
        crew_msg_idx_ = std::max(0, std::min(crew_msg_idx_, static_cast<int>(snap.crew_msgs.size()) - 1));
        // Mark viewed crew message read
        AppState& st = AppState::instance();
        StateLock lock(st.mutex());
        if (crew_msg_idx_ < static_cast<int>(st.crew_messages.size()) &&
            !st.crew_messages[crew_msg_idx_].read) {
            st.crew_messages[crew_msg_idx_].read = true;
            if (st.unread_crew_messages > 0) --st.unread_crew_messages;
        }
    } else {
        crew_msg_idx_ = 0;
    }

    uint32_t h = 2166136261U;
    h = fnv1aMix(h, snap.link.wifi_connected ? 1U : 0U);
    h = fnv1aMix(h, snap.link.mqtt_connected ? 1U : 0U);
    h = fnv1aMix(h, snap.link.ble_connected ? 1U : 0U);
    h = fnv1aMix(h, snap.link.http_fallback_mode ? 1U : 0U);
    h = fnv1aMix(h, static_cast<uint32_t>(snap.link.rssi));
    h = fnv1aMix(h, snap.link.tx_messages);
    h = fnv1aMix(h, snap.link.rx_messages);
    h = fnv1aMix(h, snap.link.acked_messages);
    h = fnv1aMix(h, static_cast<uint32_t>(snap.link.outbox_depth));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.crew_msgs.size()));
    h = fnv1aMix(h, static_cast<uint32_t>(crew_msg_idx_));
    h = fnv1aMix(h, static_cast<uint32_t>(crew_msg_scroll_line_));
    if (!snap.crew_msgs.empty()) {
        const auto& cur_m = snap.crew_msgs[crew_msg_idx_];
        h = fnv1aStr(h, cur_m.message_id);
        h = fnv1aStr(h, cur_m.text);
        h = fnv1aStr(h, cur_m.priority);
    }

    if (!full && h == prev_content_hash_) return;
    prev_content_hash_ = h;

    // Link & Outbox strip
    const bool any_wireless = snap.link.wifi_connected || snap.link.ble_connected;
    const int32_t eff_rssi  = snap.link.wifi_connected ? snap.link.rssi : (snap.link.ble_connected ? -52 : -100);
    tft_.fillRoundRect(6, 26, 308, 52, 4, kColCard);
    tft_.drawRoundRect(6, 26, 308, 52, 4, kColBorder);
    drawIconAntenna(12, 32, any_wireless, snap.link.mqtt_connected || snap.link.ble_connected, eff_rssi);

    const char* link_mode =
        (snap.link.wifi_connected && snap.link.ble_connected) ? "WIFI + BLE"
        : (snap.link.mqtt_connected ? "MQTT CONNECTED"
        : (snap.link.http_fallback_mode ? "WIFI HTTP"
        : (snap.link.wifi_connected ? "WIFI ONLY"
        : (snap.link.ble_connected ? "BLUETOOTH BLE" : "OFFLINE"))));

    char t1[56], t2[56];
    std::snprintf(t1, sizeof(t1), "LINK: %s   RSSI: %d dBm   OUTBOX: %u",
                  link_mode,
                  static_cast<int>(eff_rssi),
                  static_cast<unsigned>(snap.link.outbox_depth));
    std::snprintf(t2, sizeof(t2), "TX:%u   RX:%u   ACK:%u   RECONN:%u",
                  snap.link.tx_messages, snap.link.rx_messages,
                  snap.link.acked_messages, snap.link.mqtt_reconnects);
    tft_.setTextColor(any_wireless ? kColCyan : kColAmber);
    tft_.drawString(t1, 28, 34, 1);
    tft_.setTextColor(kColTextMuted);
    tft_.drawString(t2, 12, 54, 1);

    // Crew Messages Panel
    const bool has_msg = !snap.crew_msgs.empty();
    const bool urgent_msg = has_msg && (snap.crew_msgs[crew_msg_idx_].priority == "urgent");
    const uint16_t panel_border = !has_msg ? kColBorder : (urgent_msg ? kColRed : kColCyan);
    tft_.fillRoundRect(6, 82, 308, 128, 4, kColCard);
    tft_.drawRoundRect(6, 82, 308, 128, 4, panel_border);

    char mhdr[40];
    std::snprintf(mhdr, sizeof(mhdr), "MISSION CONTROL MSGS (%u)",
                  static_cast<unsigned>(snap.crew_msgs.size()));
    tft_.setTextColor(urgent_msg ? kColRed : kColCyan);
    tft_.drawString(mhdr, 12, 90, 1);

    if (!has_msg) {
        tft_.setTextColor(kColTextMuted);
        tft_.setTextDatum(MC_DATUM);
        tft_.drawString("No crew messages received.", 160, 150, 2);
        tft_.setTextDatum(TL_DATUM);
    } else {
        drawButton(218, 86, 44, 20, kColCardSel, kColBorder, kColCyan, "PREV", 1);
        drawButton(266, 86, 44, 20, kColCardSel, kColBorder, kColCyan, "NEXT", 1);

        const auto& m = snap.crew_msgs[crew_msg_idx_];
        const bool urgent = (m.priority == "urgent");
        char from_ln[56];
        std::snprintf(from_ln, sizeof(from_ln), "[%d/%u] %s (%s)",
                      crew_msg_idx_ + 1, static_cast<unsigned>(snap.crew_msgs.size()),
                      m.from.substr(0, 22).c_str(), urgent ? "URGENT" : "NORMAL");
        tft_.setTextColor(urgent ? kColRed : kColAmber);
        tft_.drawString(from_ln, 12, 111, 1);

        tft_.setTextColor(kColText);
        const auto lines = wrapTextLines(m.text, 36);
        const int max_scroll = std::max(0, static_cast<int>(lines.size()) - 6);
        crew_msg_scroll_line_ = std::min(crew_msg_scroll_line_, max_scroll);
        for (int i = 0; i < 6; ++i) {
            const int line_index = crew_msg_scroll_line_ + i;
            if (line_index >= static_cast<int>(lines.size())) break;
            tft_.drawString(lines[line_index].c_str(), 12, static_cast<int16_t>(126 + i * 13), 1);
        }
        if (max_scroll > 0) {
            drawButton(266, 126, 44, 26, kColCardSel, kColBorder, kColCyan, "UP", 1);
            drawButton(266, 164, 44, 26, kColCardSel, kColBorder, kColCyan, "DN", 1);
        }
    }
}

// ============================================================================
// Page 8: SOS EMERGENCY (3s Hold, 5s Cancel Countdown, Lifecycle, Cancel Req)
// ============================================================================

void UiManager::renderPageSos(const Snapshot& snap, bool full) {
    uint32_t h = 2166136261U;
    h = fnv1aMix(h, static_cast<uint32_t>(snap.sos_status));
    h = fnv1aMix(h, snap.sos_hold_ms / 100);
    h = fnv1aMix(h, snap.sos_countdown_ms / 100);
    h = fnv1aStr(h, snap.sos_event_id);
    h = fnv1aStr(h, snap.sos_by);
    h = fnv1aStr(h, snap.sos_note);

    if (!full && h == prev_content_hash_) return;
    prev_content_hash_ = h;

    tft_.fillRect(4, 24, 312, 189, kColBg);

    if (snap.sos_status == hw2::SosStatus::NONE || snap.sos_status == hw2::SosStatus::ARMING) {
        const bool arming = (snap.sos_status == hw2::SosStatus::ARMING);
        drawButton(30, 36, 260, 96,
                   arming ? kColRed : 0x5000,
                   arming ? kColAmber : kColRed,
                   kColText,
                   arming ? "KEEP HOLDING..." : "HOLD 1.3s FOR SOS", 4);

        tft_.setTextDatum(MC_DATUM);
        tft_.setTextColor(kColTextMuted);
        tft_.drawString("Touch & hold above OR hold GPIO13 button 1.3 s", 160, 144, 1);
        tft_.setTextDatum(TL_DATUM);

        // 1.3s arming progress bar
        tft_.drawRect(30, 156, 260, 16, kColBorder);
        const int16_t pw = static_cast<int16_t>((snap.sos_hold_ms * 256U) / hw2::SosStateMachine::kHoldToArmMs);
        if (pw > 0) {
            tft_.fillRect(32, 158, std::min<int16_t>(256, pw), 12, kColAmber);
        }

        if (!snap.last_sos_summary.empty()) {
            std::string log_s = "Last log: " + snap.last_sos_summary;
            tft_.setTextColor(kColTextMuted);
            tft_.drawString(log_s.c_str(), 16, 186, 1);
        }
        return;
    }

    if (snap.sos_status == hw2::SosStatus::COUNTDOWN) {
        tft_.fillRoundRect(10, 28, 300, 78, 6, 0x4000);
        tft_.drawRoundRect(10, 28, 300, 78, 6, kColRed);

        char cstr[40];
        std::snprintf(cstr, sizeof(cstr), "SENDING SOS IN %.1f s",
                      static_cast<float>(snap.sos_countdown_ms) / 1000.0f);
        tft_.setTextDatum(MC_DATUM);
        tft_.setTextColor(kColAmber);
        tft_.drawString("EMERGENCY ARMED — PRE-TX WINDOW", 160, 44, 1);
        tft_.setTextColor(kColText);
        tft_.drawString(cstr, 160, 72, 4);
        tft_.setTextDatum(TL_DATUM);

        drawButton(16, 116, 288, 88, kColGreen, kColCyan, kColText,
                   "CANCEL (ACCIDENTAL)", 4);
        return;
    }

    // Active / Received / Acknowledged / Cancel-Requested / Resolved lifecycle tracker
    const uint16_t bcol = (snap.sos_status == hw2::SosStatus::RESOLVED) ? kColGreen : kColRed;
    tft_.fillRoundRect(6, 28, 308, 134, 4, kColCard);
    tft_.drawRoundRect(6, 28, 308, 134, 4, bcol);

    char st_hdr[48];
    std::snprintf(st_hdr, sizeof(st_hdr), "SOS STATUS: %s", hw2::toString(snap.sos_status));
    tft_.setTextColor(snap.sos_status == hw2::SosStatus::RESOLVED ? kColGreen : kColAmber);
    tft_.drawString(st_hdr, 14, 36, 2);

    tft_.setTextColor(kColTextMuted);
    tft_.drawString(snap.sos_event_id.c_str(), 14, 58, 1);

    // 4-step pipeline indicator: ACT -> RCV -> ACK -> RES
    const int stage = (snap.sos_status == hw2::SosStatus::ACTIVE) ? 1 :
                      (snap.sos_status == hw2::SosStatus::RECEIVED) ? 2 :
                      (snap.sos_status == hw2::SosStatus::ACKNOWLEDGED ||
                       snap.sos_status == hw2::SosStatus::CANCEL_REQUESTED) ? 3 : 4;
    static constexpr const char* kStages[4] = {"1.ACTIVE", "2.RECVD", "3.ACKED", "4.RESOLV"};
    for (int i = 0; i < 4; ++i) {
        const bool reached = (i + 1 <= stage);
        tft_.fillRoundRect(14 + i * 74, 74, 68, 18, 3, reached ? bcol : kColHeaderBg);
        tft_.setTextColor(kColText);
        tft_.setTextDatum(MC_DATUM);
        tft_.drawString(kStages[i], 48 + i * 74, 83, 1);
    }
    tft_.setTextDatum(TL_DATUM);

    if (!snap.sos_by.empty() || !snap.sos_note.empty()) {
        std::string op = "MC (" + snap.sos_by + "): " + snap.sos_note.substr(0, 34);
        tft_.setTextColor(kColCyan);
        tft_.drawString(op.c_str(), 14, 104, 1);
    } else if (snap.sos_status == hw2::SosStatus::CANCEL_REQUESTED) {
        tft_.setTextColor(kColAmber);
        tft_.drawString("Cancel requested; stays open until MC resolves.", 14, 104, 1);
    } else {
        tft_.setTextColor(kColTextMuted);
        tft_.drawString("Persisted in outbox; retries every 5s until ACK.", 14, 104, 1);
    }

    char tr_ln[48];
    std::snprintf(tr_ln, sizeof(tr_ln), "Trigger: %s", hw2::toString(snap.sos_trig));
    tft_.setTextColor(kColTextMuted);
    tft_.drawString(tr_ln, 14, 124, 1);

    if (snap.sos_status == hw2::SosStatus::RESOLVED) {
        drawButton(24, 170, 272, 36, kColCardSel, kColGreen, kColText, "DISMISS RESOLVED SOS", 2);
    } else if (snap.sos_status != hw2::SosStatus::CANCEL_REQUESTED) {
        drawButton(24, 170, 272, 36, 0x4200, kColAmber, kColText, "REQUEST CANCEL (NOTIFY MC)", 2);
    }
}

// ============================================================================
// Page 9: DEVICE SETTINGS (Volume, Interval, Brightness Note, Diagnostics, ID)
// ============================================================================

void UiManager::renderPageSettings(const Snapshot& snap, bool full) {
    uint32_t h = 2166136261U;
    h = fnv1aMix(h, snap.volume_pct);
    h = fnv1aMix(h, snap.live_interval_ms);
    h = fnv1aMix(h, static_cast<uint32_t>(snap.sensors.max30102));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.sensors.max30205));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.sensors.mpu6050));
    h = fnv1aMix(h, static_cast<uint32_t>(snap.sensors.ds3231));
    h = fnv1aMix(h, snap.ui_lat_ms);
    h = fnv1aMix(h, snap.i2c_a_recov + snap.i2c_b_recov);

    if (!full && h == prev_content_hash_) return;
    prev_content_hash_ = h;

    tft_.fillRect(4, 24, 312, 189, kColBg);

    // Row 1: Volume controls (capped at HW2_AUDIO_MAX_VOLUME)
    tft_.setTextColor(kColCyan);
    tft_.drawString("VOLUME", 10, 38, 2);
    drawButton(96, 30, 42, 28, kColCard, kColBorder, kColCyan, "-", 2);
    char vstr[16];
    std::snprintf(vstr, sizeof(vstr), "%u%%", snap.volume_pct);
    tft_.setTextDatum(MC_DATUM);
    tft_.setTextColor(kColText);
    tft_.drawString(vstr, 176, 44, 2);
    tft_.setTextDatum(TL_DATUM);
    drawButton(214, 30, 42, 28, kColCard, kColBorder, kColCyan, "+", 2);
    drawButton(264, 30, 50, 28, kColBlue, kColCyan, kColText, "TEST", 1);

    // Row 2: Live uplink interval + Touch Calibration
    tft_.setTextColor(kColCyan);
    tft_.drawString("TX RATE", 10, 74, 2);
    drawButton(96,  66, 40, 28, snap.live_interval_ms == 1000 ? kColBlue : kColCard, kColBorder, kColText, "1s", 1);
    drawButton(142, 66, 40, 28, snap.live_interval_ms == 2000 ? kColBlue : kColCard, kColBorder, kColText, "2s", 1);
    drawButton(188, 66, 40, 28, snap.live_interval_ms == 5000 ? kColBlue : kColCard, kColBorder, kColText, "5s", 1);
    drawButton(236, 66, 78, 28, kColCard, kColAmber, kColAmber, "CAL TOUCH", 1);

    // Diagnostics & Device Identity Card
    tft_.fillRoundRect(6, 100, 308, 110, 4, kColCard);
    tft_.drawRoundRect(6, 100, 308, 110, 4, kColBorder);

    tft_.setTextColor(kColTextMuted);
    tft_.drawString("Backlight: 3.3V fixed (Dark Aero Theme active)", 12, 106, 1);

    char d1[60], d2[60], d3[60], d4[60];
    std::snprintf(d1, sizeof(d1), "PPG:%s  TMP:%s  IMU:%s  RTC:%s",
                  hw2::toString(snap.sensors.max30102),
                  hw2::toString(snap.sensors.max30205),
                  hw2::toString(snap.sensors.mpu6050),
                  hw2::toString(snap.sensors.ds3231));
    std::snprintf(d2, sizeof(d2), "TimeSrc:%s  AcqLat:%ums  UiLat:%ums  I2CRec:%u/%u",
                  hw2::toString(snap.time_src), snap.acq_lat_ms, snap.ui_lat_ms,
                  snap.i2c_a_recov, snap.i2c_b_recov);
    std::snprintf(d3, sizeof(d3), "ID: %s   FW: v%s", snap.device_id.c_str(), HW2_FW_VERSION);
    std::snprintf(d4, sizeof(d4), "Free Heap: %u KB   MicMode: %s",
                  static_cast<unsigned>(ESP.getFreeHeap() / 1024),
                  (HW2_MIC_TYPE == I2S_INMP441) ? "I2S_INMP441" :
                  ((HW2_MIC_TYPE == I2S_SPH0645) ? "I2S_SPH0645" : "ADC1_ANALOG"));

    tft_.setTextColor(kColText);
    tft_.drawString(d1, 12, 124, 1);
    tft_.setTextColor(kColCyan);
    tft_.drawString(d2, 12, 142, 1);
    tft_.setTextColor(kColText);
    tft_.drawString(d3, 12, 164, 1);
    tft_.setTextColor(kColTextMuted);
    tft_.drawString(d4, 12, 182, 1);
}

}  // namespace hw2_app
