#pragma once

#include <Arduino.h>
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>

#include <array>
#include <cstdint>
#include <deque>
#include <string>
#include <vector>

#include "hw_config.h"
#include "hw2_core.h"
#include "drivers/battery_monitor.h"

namespace hw2_app {

struct ProvisioningConfig {
    std::string wifi_ssid;
    std::string wifi_user;      // Optional WPA2-Enterprise 802.1X EAP identity/username
    std::string wifi_pass;
    std::string mqtt_host;
    uint16_t mqtt_port = 1883;
    std::string api_base_url;   // e.g. "http://192.168.1.10:8000"
    std::string device_token;   // Opaque token issued at POST /api/v1/devices
    uint8_t audio_volume_pct = 70;
    bool auto_monitor = true;
    bool touch_calibrated = false;
    std::array<uint16_t, 5> touch_cal_data{300, 3500, 300, 3500, 7};
};

struct RuntimeConfig {
    std::string astronaut_id;      // Empty -> null on wire before assignment
    std::string astronaut_name = "Unassigned";
    int32_t tz_offset_min      = 0;
    uint32_t live_interval_ms  = 1000;
    uint32_t history_batch_s   = 60;
    uint32_t heartbeat_s       = 30;
    uint8_t low_battery_pct    = 20;
    hw2::SafetyNetLimits safety_net{};
};

struct HistorySampleRecord {
    std::string ts_utc;
    std::optional<float> hr;
    hw2::Quality hr_q = hw2::Quality::DISCONNECTED;
    std::optional<float> spo2;
    hw2::Quality spo2_q = hw2::Quality::DISCONNECTED;
    std::optional<float> temp;
    hw2::Quality temp_q = hw2::Quality::DISCONNECTED;
    hw2::Activity activity = hw2::Activity::UNKNOWN;
    float enmo_mg = 0.0f;
    hw2::AlertLevel overall = hw2::AlertLevel::UNRELIABLE;
};

struct CrewMessageItem {
    std::string message_id;
    std::string from;
    std::string text;
    std::string at_utc;
    std::string priority = "normal";
    bool read = false;
};

struct AssistantCitation {
    int n = 1;
    std::string title;
    int year = 0;
};

struct AssistantTurn {
    std::string request_id;
    std::string question;
    std::string answer;
    std::string intent;
    std::string audio_url;
    std::string error;
    uint32_t latency_ms = 0;
    std::vector<AssistantCitation> sources;
};

struct SosLogEntry {
    std::string event_id;
    hw2::SosStatus status = hw2::SosStatus::ACTIVE;
    hw2::SosTrigger trigger = hw2::SosTrigger::BUTTON;
    std::string triggered_utc;
    std::string operator_by;
    std::string operator_note;
    std::string updated_utc;
};

struct SensorHealthMap {
    hw2::SensorHealth max30102 = hw2::SensorHealth::MISSING;
    hw2::SensorHealth max30205 = hw2::SensorHealth::MISSING;
    hw2::SensorHealth mpu6050  = hw2::SensorHealth::MISSING;
    hw2::SensorHealth ds3231   = hw2::SensorHealth::MISSING;
    hw2::SensorHealth touch    = hw2::SensorHealth::OK;
    hw2::SensorHealth mic      = hw2::SensorHealth::OK;
    hw2::SensorHealth speaker  = hw2::SensorHealth::OK;
};

struct LinkTelemetry {
    bool wifi_connected      = false;
    bool mqtt_connected      = false;
    bool ble_connected       = false;
    bool http_fallback_mode  = false;
    int32_t rssi             = -100;
    uint32_t tx_messages     = 0;
    uint32_t rx_messages     = 0;
    uint32_t acked_messages  = 0;
    uint32_t mqtt_reconnects = 0;
    size_t outbox_depth      = 0;
    uint32_t last_sync_ms    = 0;
};

// RAII Mutex Lock Guard for AppState
class StateLock {
public:
    explicit StateLock(SemaphoreHandle_t mtx) : mtx_(mtx) {
        if (mtx_) xSemaphoreTakeRecursive(mtx_, portMAX_DELAY);
    }
    ~StateLock() {
        if (mtx_) xSemaphoreGiveRecursive(mtx_);
    }
    StateLock(const StateLock&) = delete;
    StateLock& operator=(const StateLock&) = delete;

private:
    SemaphoreHandle_t mtx_;
};

class AppState {
public:
    static AppState& instance();

    void initIdentity();
    SemaphoreHandle_t mutex() const { return mtx_; }

    // Timekeeping (thread-safe)
    int64_t nowUtcMs() const;
    int64_t nowUtcSeconds() const;
    std::string nowIso8601Utc() const;
    hw2::TimeSource timeSource() const;
    void setTimeFromNtp(int64_t epoch_s);
    void setTimeFromRtc(int64_t epoch_s, bool osf_flag);
    void setTimeFromServerOrCli(int64_t epoch_s);

    // Waveform ring buffer push (100 Hz decimated to 25 Hz for smooth 4.8s TFT trace)
    void pushWaveformPoint(float filtered_ir);

    // Public state fields (access under StateLock(AppState::instance().mutex()))
    std::string device_id;
    std::string boot_id;
    hw2::SequenceGenerator seq_gen;

    ProvisioningConfig prov;
    RuntimeConfig config;

    // Monitoring session
    bool monitoring                = false;
    std::string session_id;
    uint32_t session_samples       = 0;
    int64_t session_start_epoch_s  = 0;

    // Latest 1 Hz physiological, motion, alert & power snapshot
    hw2::PpgResult ppg;
    hw2::SkinTempResult temp;
    hw2::MotionResult motion;
    hw2::AlertTickOutput alerts;
    hw2::PersonalBaseline baseline;
    bool has_approved_baseline     = false;
    hw2_drivers::BatteryReading battery;
    SensorHealthMap sensors;
    LinkTelemetry link;

    // Waveform ring buffer (120 points @ 25 Hz)
    static constexpr size_t kWaveformPoints = 120;
    std::array<int16_t, kWaveformPoints> waveform_ring{};
    size_t waveform_head = 0;

    // End-to-end latency instrumentation
    uint32_t acq_lat_ms               = 0;  // Sensor FIFO + DSP + Alert Engine tick duration
    uint32_t last_sensor_tick_ms      = 0;  // millis() when latest 1 Hz reading published
    uint32_t sensor_to_display_lat_ms = 0;  // Measured sensor-to-TFT render latency

    // Protocol subsystems
    hw2::SosStateMachine sos;
    std::vector<SosLogEntry> sos_log;
    hw2::ReminderScheduler reminders;
    std::deque<CrewMessageItem> crew_messages;
    uint32_t unread_crew_messages = 0;

    // AI Assistant state
    std::deque<AssistantTurn> assistant_history;
    bool assistant_pending         = false;
    std::string pending_req_id;
    std::string pending_question;
    uint32_t pending_req_sent_ms   = 0;
    bool audio_recording           = false;
    bool audio_playing             = false;
    std::string audio_status_msg   = "Ready";

    // Diagnostics counters
    uint32_t i2c_a_recoveries      = 0;
    uint32_t i2c_b_recoveries      = 0;
    uint32_t tft_diag_id           = 0;

private:
    AppState();

    SemaphoreHandle_t mtx_ = nullptr;
    mutable portMUX_TYPE time_spinlock_ = portMUX_INITIALIZER_UNLOCKED;
    hw2::TimeSource time_src_ = hw2::TimeSource::UPTIME;
    int64_t base_epoch_ms_    = 0;
    uint64_t base_uptime_ms_  = 0;
    uint8_t wf_decim_         = 0;
};

// Cross-task requests dispatched cleanly without blocking UI or Sensor tasks
void requestStartMonitoring();
void requestStopMonitoring();
void requestSendAssistantText(const std::string& question, bool want_audio);
void requestReadAloudUrl(const std::string& audio_url);
void requestStartPushToTalk();
void requestStopPushToTalk();
void requestPlayTonePattern(uint8_t pattern_id);  // 1=amber, 2=red, 3=sos, 4=reminder
void requestSosHoldStart(hw2::SosTrigger trigger);
void requestSosHoldRelease();
void requestTriggerSosCountdown(hw2::SosTrigger trigger);
void requestCancelOrRequestCancelSos();
void requestDismissFallPrompt();
void requestSaveProvisioning();
void requestPersistReminders();
void requestQueueReminderEvent(const hw2::ReminderEventOut& ev);
bool requestSyncRtcEpoch(int64_t epoch_s);

}  // namespace hw2_app
