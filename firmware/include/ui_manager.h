#pragma once

#include <Arduino.h>
#include <TFT_eSPI.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>

#include <array>
#include <atomic>
#include <cstdint>
#include <string>
#include <vector>

#include "app_state.h"
#include "hw_config.h"

namespace hw2_app {

enum class UiPage : uint8_t {
    HOME          = 0,
    VITALS        = 1,
    MOTION        = 2,
    HEALTH_STATUS = 3,
    REMINDERS     = 4,
    AI_ASSISTANT  = 5,
    COMMUNICATION = 6,
    SOS           = 7,
    SETTINGS      = 8,
    COUNT         = 9
};

// Exclusive SPI owner (Core 1, Priority 3):
// Drives 320x240 landscape TFT (ILI9341/ST7789/ILI9488) and XPT2046 resistive touch.
// Enforces dirty-rectangle partial redraws, custom vector icons, and strict quality
// gating (UNRELIABLE is grey + diagonal stripes, never rendered green, never fake numbers).
class UiManager {
public:
    static UiManager& instance();

    void begin();
    void startTask();

    // Thread-safe page jump & diagnostic requests (executed inside UITask)
    void requestPage(UiPage page);
    void notifyNewCrewMessage();
    void requestTftDiag();
    void requestTouchDiagnostics();
    void requestTouchCalibration();
    void requestMonitoringPreview(bool active);

    UiPage currentPage() const { return static_cast<UiPage>(current_page_.load()); }

private:
    UiManager() = default;

    struct Snapshot {
        std::string device_id;
        std::string astronaut_id;
        std::string astronaut_name;
        int32_t tz_offset_min      = 0;
        uint32_t live_interval_ms  = 1000;
        uint8_t volume_pct         = 70;

        bool monitoring            = false;
        std::string session_id;
        uint32_t session_samples   = 0;
        int64_t now_epoch_s        = 0;
        hw2::TimeSource time_src   = hw2::TimeSource::UPTIME;

        hw2::PpgResult ppg;
        hw2::SkinTempResult temp;
        hw2::MotionResult motion;
        hw2::AlertTickOutput alerts;
        hw2::PersonalBaseline baseline;
        bool has_baseline          = false;
        hw2_drivers::BatteryReading battery;
        SensorHealthMap sensors;
        LinkTelemetry link;

        std::array<int16_t, AppState::kWaveformPoints> waveform{};
        size_t waveform_head       = 0;
        uint32_t acq_lat_ms        = 0;
        uint32_t last_sensor_ms    = 0;
        uint32_t ui_lat_ms         = 0;
        uint32_t i2c_a_recov       = 0;
        uint32_t i2c_b_recov       = 0;

        // SOS state
        hw2::SosStatus sos_status  = hw2::SosStatus::NONE;
        hw2::SosTrigger sos_trig   = hw2::SosTrigger::BUTTON;
        std::string sos_event_id;
        std::string sos_by;
        std::string sos_note;
        uint32_t sos_hold_ms       = 0;
        uint32_t sos_countdown_ms  = 0;
        std::string last_sos_summary;

        // Reminders
        std::vector<hw2::ReminderItem> reminders;
        size_t due_reminders       = 0;

        // Crew messages
        std::vector<CrewMessageItem> crew_msgs;
        uint32_t unread_msgs       = 0;

        // AI Assistant
        AssistantTurn latest_turn{};
        bool has_turn              = false;
        bool assistant_pending     = false;
        std::string pending_q;
        uint32_t pending_elapsed_s = 0;
        bool audio_recording       = false;
        bool audio_playing         = false;
        std::string audio_status;
    };

    static void taskEntry(void* arg);
    void taskLoop();

    Snapshot captureSnapshot();
    void pollTouch(const Snapshot& snap);
    void handleTouchDown(uint16_t x, uint16_t y, const Snapshot& snap);
    void handleTouchHold(uint16_t x, uint16_t y, const Snapshot& snap);
    void handleTouchUp(uint16_t x, uint16_t y, const Snapshot& snap);

    void executeTftDiagInternal();
    void executeTouchCalibrationInternal();

    // Chrome & overlays
    void renderHeader(const Snapshot& snap, bool full);
    void renderFooter(bool full);
    void renderFallOverlay(const Snapshot& snap, bool full);

    // 9 Pages
    void renderPageHome(const Snapshot& snap, bool full);
    void renderPageVitals(const Snapshot& snap, bool full);
    void renderPageMotion(const Snapshot& snap, bool full);
    void renderPageHealth(const Snapshot& snap, bool full);
    void renderPageReminders(const Snapshot& snap, bool full);
    void renderPageAssistant(const Snapshot& snap, bool full);
    void renderPageComms(const Snapshot& snap, bool full);
    void renderPageSos(const Snapshot& snap, bool full);
    void renderPageSettings(const Snapshot& snap, bool full);

    // Aerospace UI primitives & custom geometric icons
    uint16_t alertColor(hw2::AlertLevel lvl, bool monitoring = true) const;
    void drawStatusBadge(int16_t x, int16_t y, int16_t w, int16_t h,
                         hw2::AlertLevel lvl, const char* label, bool monitoring = true);
    void drawStripedRect(int16_t x, int16_t y, int16_t w, int16_t h,
                         uint16_t bg_col, uint16_t stripe_col, uint16_t border_col);
    void drawButton(int16_t x, int16_t y, int16_t w, int16_t h,
                    uint16_t fill_col, uint16_t border_col, uint16_t text_col,
                    const char* label, uint8_t font = 2);

    void drawIconHeart(int16_t x, int16_t y, uint16_t col);
    void drawIconLungs(int16_t x, int16_t y, uint16_t col);
    void drawIconThermometer(int16_t x, int16_t y, uint16_t col);
    void drawIconCompass(int16_t x, int16_t y, uint16_t col);
    void drawIconBattery(int16_t x, int16_t y, uint8_t pct, bool charging, bool valid);
    void drawIconAntenna(int16_t x, int16_t y, bool wifi_ok, bool mqtt_ok, int32_t rssi);
    void drawIconClock(int16_t x, int16_t y, uint16_t col);

    TFT_eSPI tft_{};
    TaskHandle_t task_handle_ = nullptr;

    std::atomic<uint8_t> current_page_{static_cast<uint8_t>(UiPage::HOME)};
    std::atomic<int8_t> requested_page_{-1};
    std::atomic<bool> diag_requested_{false};
    std::atomic<bool> touch_diag_requested_{false};
    std::atomic<bool> touch_cal_requested_{false};
    std::atomic<bool> select_latest_msg_{false};
    std::atomic<int8_t> monitoring_preview_{-1};

    bool full_redraw_                = true;
    bool prev_fall_overlay_          = false;
    uint32_t last_sensor_rendered_ms_ = 0;
    bool home_dynamic_initialized_   = false;
    bool home_prev_monitoring_       = false;
    uint32_t last_vitals_waveform_draw_ms_ = 0;

    // Touch state
    bool touch_was_down_      = false;
    bool touch_diag_enabled_  = false;
    uint32_t last_touch_diag_ms_ = 0;
    bool sos_touch_holding_   = false;
    uint16_t last_touch_x_    = 0;
    uint16_t last_touch_y_    = 0;
    uint32_t last_tap_ms_     = 0;

    // Dirty-check caches for partial redraw
    uint32_t prev_header_hash_  = 0;
    uint32_t prev_content_hash_ = 0;
    uint8_t prev_fall_rem_s_    = 255;

    // Page-local interactive state
    int reminder_sel_idx_      = 0;
    uint8_t reminder_preset_   = 0;
    bool reminder_compose_open_ = false;
    bool reminder_compose_keyboard_ = false;
    bool reminder_time_entry_open_ = false;
    bool reminder_time_invalid_ = false;
    uint8_t reminder_category_index_ = 0;
    uint8_t reminder_offset_index_ = 0;
    std::string reminder_title_buffer_;
    std::string reminder_time_buffer_;
    bool kb_open_              = false;
    std::string kb_buffer_;
    int assistant_scroll_line_ = 0;
    int crew_msg_idx_          = 0;
    int crew_msg_scroll_line_  = 0;
};

}  // namespace hw2_app
