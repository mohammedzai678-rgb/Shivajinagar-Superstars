#include <Arduino.h>
#include <WiFi.h>
#include <Wire.h>
#include <esp_system.h>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <freertos/semphr.h>
#include <freertos/task.h>

#include <atomic>
#include <cstdio>
#include <cstring>
#include <deque>
#include <string>
#include <type_traits>

#include "app_state.h"
#include "audio_manager.h"
#include "drivers/battery_monitor.h"
#include "drivers/ds3231_driver.h"
#include "drivers/max30102_driver.h"
#include "drivers/max30205_driver.h"
#include "drivers/mpu6050_driver.h"
#include "hw2_core.h"
#include "hw_config.h"
#include "serial_console.h"
#include "storage_manager.h"
#include "transport.h"
#include "ui_manager.h"

namespace hw2_app {

namespace {

// ---- Hardware Peripheral Instances -----------------------------------------
// Bus A / Wire / GPIO32-33: MAX30102, MAX30205, and MPU6050 (addresses differ).
// Bus B / Wire1 / GPIO25-26: DS3231 RTC and its optional AT24C32 EEPROM.
hw2_drivers::Max30102Driver g_max30102(Wire, hw2_cfg::kAddrMax30102);
hw2_drivers::Max30205Driver g_max30205(Wire);
hw2_drivers::Mpu6050Driver  g_mpu6050(Wire, hw2_cfg::kAddrMpu6050);
hw2_drivers::Ds3231Driver   g_ds3231(Wire1, hw2_cfg::kAddrDs3231);
hw2_drivers::BatteryMonitor g_battery_mon;

SemaphoreHandle_t g_i2c_a_mtx = nullptr;
SemaphoreHandle_t g_i2c_b_mtx = nullptr;
bool g_i2c_b_started = false;

// ---- Biomedical DSP & Alert Engine Instances (Owned by SensorTask) ---------
hw2::PpgProcessor      g_ppg_proc;
hw2::SkinTempProcessor g_temp_proc;
hw2::MotionProcessor   g_motion_proc;
hw2::AlertEngine       g_alert_engine;

// ---- RTOS Task Handles & Command Queues ------------------------------------
TaskHandle_t g_sos_task_handle    = nullptr;
TaskHandle_t g_sensor_task_handle = nullptr;

enum class SosCmdType : uint8_t {
    HOLD_START = 1,
    HOLD_RELEASE,
    START_COUNTDOWN,
    CANCEL_OR_REQ
};

struct SosCmd {
    SosCmdType type = SosCmdType::HOLD_START;
    hw2::SosTrigger trigger = hw2::SosTrigger::BUTTON;
};

QueueHandle_t g_sos_cmd_q = nullptr;

enum class SensorCmdType : uint8_t {
    START_MONITORING = 1,
    STOP_MONITORING,
    DISMISS_FALL_PROMPT,
    SYNC_RTC_EPOCH
};

struct SensorCmd {
    SensorCmdType type = SensorCmdType::START_MONITORING;
    int64_t epoch_s    = 0;
};

QueueHandle_t g_sensor_cmd_q = nullptr;

// Non-blocking network/flash work offloaded from Core 1 (SensorTask/UITask) to Core 0
enum class DispatchType : uint8_t {
    PUBLISH_LIVE = 1,
    ASSISTANT_TEXT,
    SAVE_PROVISIONING,
    REMINDER_EVENT
};

struct DispatchItem {
    DispatchType type = DispatchType::PUBLISH_LIVE;
    bool want_audio   = false;
    char text[128]{};
};
static_assert(std::is_trivially_copyable_v<DispatchItem>,
              "FreeRTOS queue items must be trivially copyable");

QueueHandle_t g_dispatch_q = nullptr;
SemaphoreHandle_t g_reminder_ev_mtx = nullptr;
std::deque<hw2::ReminderEventOut> g_reminder_ev_q;

// ---- GPIO13 Physical SOS Button ISR ----------------------------------------
void IRAM_ATTR onSosButtonIsr() {
    BaseType_t hpw = pdFALSE;
    if (g_sos_task_handle) {
        vTaskNotifyGiveFromISR(g_sos_task_handle, &hpw);
    }
    if (hpw == pdTRUE) {
        portYIELD_FROM_ISR();
    }
}

// ---- I2C Bus Unstick & Recovery Helpers ------------------------------------
// Generates 9 manual SCL pulses + STOP condition if a slave holds SDA low
void pulseI2cBusClear(int sda_pin, int scl_pin) {
    pinMode(sda_pin, INPUT_PULLUP);
    pinMode(scl_pin, OUTPUT);
    for (int i = 0; i < 9; ++i) {
        if (digitalRead(sda_pin) == HIGH) break;
        digitalWrite(scl_pin, LOW);
        delayMicroseconds(10);
        digitalWrite(scl_pin, HIGH);
        delayMicroseconds(10);
    }
    // Generate STOP condition
    pinMode(sda_pin, OUTPUT);
    digitalWrite(sda_pin, LOW);
    delayMicroseconds(10);
    digitalWrite(scl_pin, HIGH);
    delayMicroseconds(10);
    digitalWrite(sda_pin, HIGH);
    delayMicroseconds(10);
}

void initI2cBusA(bool is_recovery, bool monitoring_active) {
    xSemaphoreTake(g_i2c_a_mtx, portMAX_DELAY);
    if (is_recovery) {
        Wire.end();
        pulseI2cBusClear(hw2_cfg::kPinI2cASda, hw2_cfg::kPinI2cAScl);
    }
    Wire.begin(hw2_cfg::kPinI2cASda, hw2_cfg::kPinI2cAScl, hw2_cfg::kI2cAFreqHz);
    Wire.setTimeOut(50);

    const auto st102 = g_max30102.begin();
    const auto st205 = g_max30205.begin(hw2_cfg::kAddrMax30205Min, hw2_cfg::kAddrMax30205Max);
    const auto st_mpu = g_mpu6050.begin();
    if (st_mpu == hw2_drivers::DriverStatus::OK && !is_recovery) {
        // Average a longer stationary window to suppress gyro zero-rate drift.
        g_mpu6050.calibrateGyroBias(80);
    }
    if (!monitoring_active) {
        if (st102 == hw2_drivers::DriverStatus::OK) g_max30102.setShutdown(true);
        if (st205 == hw2_drivers::DriverStatus::OK) g_max30205.setShutdown(true);
    }
    xSemaphoreGive(g_i2c_a_mtx);

    AppState& st = AppState::instance();
    StateLock lock(st.mutex());
    st.sensors.max30102 = (st102 == hw2_drivers::DriverStatus::OK)
                              ? hw2::SensorHealth::OK : hw2::SensorHealth::MISSING;
    st.sensors.max30205 = (st205 == hw2_drivers::DriverStatus::OK)
                              ? hw2::SensorHealth::OK : hw2::SensorHealth::MISSING;
    st.sensors.mpu6050 = (st_mpu == hw2_drivers::DriverStatus::OK)
                             ? hw2::SensorHealth::OK : hw2::SensorHealth::MISSING;
    if (is_recovery) ++st.i2c_a_recoveries;
}

void initI2cBusB(bool is_recovery, bool monitoring_active) {
    // Keep the RTC and its EEPROM on their own Wire1 bus. The RTC and MPU both
    // use address 0x68, so the MPU is assigned to Bus A. Initialize Wire1 once; periodic
    // retries below re-probe devices without needlessly resetting the bus.
    xSemaphoreTake(g_i2c_b_mtx, portMAX_DELAY);
    if (!g_i2c_b_started) {
        Wire1.begin(hw2_cfg::kPinI2cBSda, hw2_cfg::kPinI2cBScl, hw2_cfg::kI2cBFreqHz);
        Wire1.setTimeOut(50);
        g_i2c_b_started = true;
    }
    const auto st_rtc = g_ds3231.begin();
    int64_t rtc_epoch = 0;
    bool rtc_osf      = true;
    const bool rtc_ok = (st_rtc == hw2_drivers::DriverStatus::OK &&
                         g_ds3231.readUtcEpoch(rtc_epoch, rtc_osf) == hw2_drivers::DriverStatus::OK);
    xSemaphoreGive(g_i2c_b_mtx);

    AppState& st = AppState::instance();
    if (rtc_ok && rtc_epoch > 946684800LL) {
        st.setTimeFromRtc(rtc_epoch, rtc_osf);
    }
    StateLock lock(st.mutex());
    st.sensors.ds3231  = (st_rtc == hw2_drivers::DriverStatus::OK)
                             ? hw2::SensorHealth::OK : hw2::SensorHealth::MISSING;
    if (is_recovery) ++st.i2c_b_recoveries;
}

// ---- Highest-Priority Emergency Task: SOSTask (Priority 6, Core 1) ---------
void sosTaskEntry(void* /*arg*/) {
    pinMode(hw2_cfg::kPinSosButton, INPUT_PULLUP);
    attachInterrupt(digitalPinToInterrupt(hw2_cfg::kPinSosButton), onSosButtonIsr, CHANGE);

    bool hw_btn_pressed         = false;
    uint32_t last_debounce_ms   = 0;
    bool raw_last               = (digitalRead(hw2_cfg::kPinSosButton) == LOW);
    uint32_t last_countdown_beep = 0;

    while (true) {
        // Wake immediately on GPIO13 edge interrupt OR poll every 40 ms (25 Hz)
        ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(40));
        const uint64_t now_ms = millis();

        // 1. Debounce physical GPIO13 active-low SOS button (35 ms debounce)
        const bool raw_now = (digitalRead(hw2_cfg::kPinSosButton) == LOW);
        if (raw_now != raw_last) {
            raw_last         = raw_now;
            last_debounce_ms = static_cast<uint32_t>(now_ms);
        }
        if ((static_cast<uint32_t>(now_ms) - last_debounce_ms) >= 35 && raw_now != hw_btn_pressed) {
            hw_btn_pressed = raw_now;
            AppState& st = AppState::instance();
            bool fall_was_active = false;
            {
                StateLock lock(st.mutex());
                fall_was_active = st.motion.fall_prompt_active;
            }
            if (hw_btn_pressed && fall_was_active) {
                // ALERT_ENGINE_SPEC.md §5: Any touch or button press cancels "ARE YOU OK?"
                requestDismissFallPrompt();
            } else if (hw_btn_pressed) {
                StateLock lock(st.mutex());
                if (st.sos.status() == hw2::SosStatus::COUNTDOWN) {
                    // Pressing button again during 5s countdown cancels accidental trigger
                    st.sos.cancelOrRequestCancel(st.nowUtcSeconds());
                } else {
                    st.sos.onHoldStart(hw2::SosTrigger::BUTTON, now_ms);
                }
            } else {
                StateLock lock(st.mutex());
                st.sos.onHoldRelease(now_ms);
            }
        }

        // 2. Process queued touchscreen / cross-task SOS commands
        SosCmd cmd{};
        while (xQueueReceive(g_sos_cmd_q, &cmd, 0) == pdTRUE) {
            AppState& st = AppState::instance();
            hw2::SosTransitionOut tr{};
            {
                StateLock lock(st.mutex());
                switch (cmd.type) {
                    case SosCmdType::HOLD_START:
                        st.sos.onHoldStart(cmd.trigger, now_ms);
                        break;
                    case SosCmdType::HOLD_RELEASE:
                        st.sos.onHoldRelease(now_ms);
                        break;
                    case SosCmdType::START_COUNTDOWN:
                        st.sos.startCountdown(cmd.trigger, now_ms);
                        break;
                    case SosCmdType::CANCEL_OR_REQ:
                        tr = st.sos.cancelOrRequestCancel(st.nowUtcSeconds());
                        break;
                }
            }
            if (tr.emit_sos_event) {
                CommsManager::instance().enqueueSosEvent(tr);
            }
        }

        // 3. Advance SOS state machine (1.3s hold -> 5.0s countdown -> ACTIVE transmission)
        hw2::SosTransitionOut tick_tr{};
        hw2::SosStatus cur_st = hw2::SosStatus::NONE;
        {
            AppState& st = AppState::instance();
            const int64_t now_ep = st.nowUtcSeconds();
            StateLock lock(st.mutex());
            const hw2::SosStatus prev_st = st.sos.status();
            tick_tr = st.sos.update(now_ms, now_ep, st.device_id,
                                    static_cast<uint16_t>(esp_random() & 0xFFFFU));
            cur_st  = st.sos.status();
            if (prev_st != hw2::SosStatus::COUNTDOWN && cur_st == hw2::SosStatus::COUNTDOWN) {
                last_countdown_beep = 0;  // Chirp immediately on countdown entry
            }
        }

        if (cur_st == hw2::SosStatus::COUNTDOWN &&
            (static_cast<uint32_t>(now_ms) - last_countdown_beep >= 1000)) {
            last_countdown_beep = static_cast<uint32_t>(now_ms);
            requestPlayTonePattern(static_cast<uint8_t>(TonePattern::SOS));
        }

        if (tick_tr.emit_sos_event) {
            requestPlayTonePattern(static_cast<uint8_t>(TonePattern::SOS));
            CommsManager::instance().enqueueSosEvent(tick_tr);
        }
    }
}

// ---- Core 0 Async Dispatch Worker (Keeps SensorTask/UITask 100% Non-Blocking)
void dispatchTaskEntry(void* /*arg*/) {
    DispatchItem item{};
    while (true) {
        if (xQueueReceive(g_dispatch_q, &item, portMAX_DELAY) != pdTRUE) {
            continue;
        }
        switch (item.type) {
            case DispatchType::PUBLISH_LIVE:
                CommsManager::instance().publishLiveVitals();
                break;
            case DispatchType::ASSISTANT_TEXT:
                CommsManager::instance().sendAssistantTypedRequest(std::string(item.text), item.want_audio);
                break;
            case DispatchType::SAVE_PROVISIONING: {
                ProvisioningConfig copy;
                {
                    AppState& st = AppState::instance();
                    StateLock lock(st.mutex());
                    copy = st.prov;
                }
                StorageManager::instance().saveProvisioning(copy);
                break;
            }
            case DispatchType::REMINDER_EVENT: {
                StorageManager::instance().markRemindersDirty();
                while (true) {
                    hw2::ReminderEventOut rev{};
                    bool has_ev = false;
                    if (g_reminder_ev_mtx) {
                        xSemaphoreTake(g_reminder_ev_mtx, portMAX_DELAY);
                        if (!g_reminder_ev_q.empty()) {
                            rev = std::move(g_reminder_ev_q.front());
                            g_reminder_ev_q.pop_front();
                            has_ev = true;
                        }
                        xSemaphoreGive(g_reminder_ev_mtx);
                    }
                    if (!has_ev) break;
                    CommsManager::instance().enqueueReminderEvent(rev);
                }
                break;
            }
        }
    }
}

// ---- Real-Time Biomedical Sensor & Alert Engine Task (Priority 5, Core 1) --
void sensorTaskEntry(void* /*arg*/) {
    g_battery_mon.begin();
    initI2cBusA(false, false);
    initI2cBusB(false, false);

    // Enable Wi-Fi modem sleep for wearable power efficiency
    WiFi.setSleep(true);

    bool should_auto_start = false;
    {
        AppState& st = AppState::instance();
        StateLock lock(st.mutex());
        g_alert_engine.setDeviceId(st.device_id);
        g_alert_engine.setSafetyNet(st.config.safety_net);
        g_alert_engine.setBaseline(st.baseline);
        st.battery = g_battery_mon.sample();
        should_auto_start = st.prov.auto_monitor &&
                            !st.prov.wifi_ssid.empty() &&
                            !st.prov.device_token.empty();
    }
    if (should_auto_start) {
        requestStartMonitoring();
    }

    TickType_t last_wake = xTaskGetTickCount();
    uint32_t sub_tick_50hz      = 0;
    int64_t monotonic_sec       = 0;
    uint32_t last_live_pub_ms   = 0;
    uint32_t last_bus_recov_ms  = 0;
    uint32_t last_rtc_poll_s    = 0;
    bool low_batt_alert_active  = false;
    std::string low_batt_alr_id;

    while (true) {
        // 1. Handle queued control commands (START / STOP / FALL DISMISS / RTC WRITE)
        SensorCmd cmd{};
        while (xQueueReceive(g_sensor_cmd_q, &cmd, 0) == pdTRUE) {
            AppState& st = AppState::instance();
            if (cmd.type == SensorCmdType::START_MONITORING) {
                xSemaphoreTake(g_i2c_a_mtx, portMAX_DELAY);
                if (!g_max30102.isConnected()) g_max30102.begin();
                else                           g_max30102.begin();  // Reset FIFO cleanly
                if (!g_max30205.isConnected()) g_max30205.begin();
                else                           g_max30205.setShutdown(false);
                xSemaphoreGive(g_i2c_a_mtx);

                g_ppg_proc.reset();
                g_temp_proc.reset();
                g_motion_proc.reset();
                g_alert_engine.reset();

                const int64_t now_ep = st.nowUtcSeconds();
                std::string sess_id;
                bool save_prov = false;
                {
                    StateLock lock(st.mutex());
                    g_alert_engine.setDeviceId(st.device_id);
                    g_alert_engine.setSafetyNet(st.config.safety_net);
                    g_alert_engine.setBaseline(st.baseline);

                    sess_id                  = hw2::formatSessionId(st.device_id, now_ep);
                    st.monitoring            = true;
                    st.session_id            = sess_id;
                    st.session_samples       = 0;
                    st.session_start_epoch_s = now_ep;
                    st.waveform_ring.fill(0);
                    if (!st.prov.auto_monitor) {
                        st.prov.auto_monitor = true;
                        save_prov = true;
                    }
                }
                if (save_prov) requestSaveProvisioning();
                CommsManager::instance().enqueueSessionEvent(sess_id, true, 0);
                CommsManager::instance().publishDeviceStatus(true);
            } else if (cmd.type == SensorCmdType::STOP_MONITORING) {
                // Put optical & thermal sensors in hardware standby (< 5 uA)
                xSemaphoreTake(g_i2c_a_mtx, portMAX_DELAY);
                g_max30102.setShutdown(true);
                g_max30205.setShutdown(true);
                xSemaphoreGive(g_i2c_a_mtx);

                std::string sess_id;
                uint32_t samples = 0;
                bool was_mon = false;
                bool save_prov = false;
                {
                    StateLock lock(st.mutex());
                    was_mon       = st.monitoring;
                    sess_id       = st.session_id;
                    samples       = st.session_samples;
                    st.monitoring = false;
                    st.ppg        = hw2::PpgResult{};
                    st.temp       = hw2::SkinTempResult{};
                    if (st.prov.auto_monitor) {
                        st.prov.auto_monitor = false;
                        save_prov = true;
                    }
                }
                if (save_prov) requestSaveProvisioning();
                g_alert_engine.setExternalSystemAlert(hw2::AlertLevel::GREEN);
                if (was_mon && !sess_id.empty()) {
                    CommsManager::instance().enqueueSessionEvent(sess_id, false, samples);
                    CommsManager::instance().flushHistoryBatches();
                    CommsManager::instance().publishDeviceStatus(true);
                }
            } else if (cmd.type == SensorCmdType::DISMISS_FALL_PROMPT) {
                if (g_motion_proc.dismissFallPrompt()) {
                    StateLock lock(st.mutex());
                    st.motion.fall_prompt_active = false;
                }
            } else if (cmd.type == SensorCmdType::SYNC_RTC_EPOCH) {
                xSemaphoreTake(g_i2c_b_mtx, portMAX_DELAY);
                if (g_ds3231.isConnected() || g_ds3231.begin() == hw2_drivers::DriverStatus::OK) {
                    g_ds3231.writeUtcEpoch(cmd.epoch_s);
                }
                xSemaphoreGive(g_i2c_b_mtx);
            }
        }

        bool is_monitoring = false;
        {
            AppState& st = AppState::instance();
            StateLock lock(st.mutex());
            is_monitoring = st.monitoring;
        }

        // 2. High-Rate Acquisition Step (50 Hz loop -> drains 100 Hz MAX30102 FIFO + 50 Hz MPU6050)
        if (is_monitoring) {
            xSemaphoreTake(g_i2c_a_mtx, portMAX_DELAY);
            hw2_drivers::Max30102Sample fifo_samples[12];
            size_t ppg_count = 0;
            auto ppg_st = hw2_drivers::DriverStatus::NOT_FOUND;
            bool ppg_conn = g_max30102.isConnected();
            if (ppg_conn) ppg_st = g_max30102.readFifo(fifo_samples, 12, ppg_count);
            ppg_conn = g_max30102.isConnected();
            xSemaphoreGive(g_i2c_a_mtx);

            g_ppg_proc.setDisconnected(!ppg_conn);
            if (ppg_st == hw2_drivers::DriverStatus::OK && ppg_count > 0) {
                AppState& st = AppState::instance();
                for (size_t i = 0; i < ppg_count; ++i) {
                    g_ppg_proc.pushSample(fifo_samples[i].red, fifo_samples[i].ir);
                }
                StateLock lock(st.mutex());
                // Push 2 samples -> decimated inside pushWaveformPoint to 25 Hz
                for (size_t i = 0; i < ppg_count; ++i) {
                    st.pushWaveformPoint(st.ppg.latest_filtered_ir);
                }
            }
        }

        // Sample 50 Hz MPU6050 IMU when monitoring (or 10 Hz light check when idle)
        if (is_monitoring || (sub_tick_50hz % 5 == 0)) {
            xSemaphoreTake(g_i2c_a_mtx, portMAX_DELAY);
            hw2_drivers::ImuSample imu{};
            auto imu_st = hw2_drivers::DriverStatus::NOT_FOUND;
            bool imu_conn = g_mpu6050.isConnected();
            if (imu_conn) imu_st = g_mpu6050.readSample(imu);
            imu_conn = g_mpu6050.isConnected();
            xSemaphoreGive(g_i2c_a_mtx);

            g_motion_proc.setDisconnected(!imu_conn);
            if (imu_st == hw2_drivers::DriverStatus::OK) {
                g_motion_proc.pushSample(imu.ax_g, imu.ay_g, imu.az_g,
                                         imu.gx_dps, imu.gy_dps, imu.gz_dps,
                                         is_monitoring ? 0.02f : 0.10f);
            }
        }

        // 3. 1-Hz Biomedical DSP, Alert Engine, RTC & Battery Evaluation (every 50 x 20ms = 1.000s)
        ++sub_tick_50hz;
        if (sub_tick_50hz >= 50) {
            sub_tick_50hz = 0;
            const uint32_t t_acq_start = millis();

            // 3a. Read MAX30205 wrist skin temperature (1 Hz while monitoring)
            bool temp_conn = g_max30205.isConnected();
            if (is_monitoring) {
                float skin_c = 0.0f;
                auto tst = hw2_drivers::DriverStatus::NOT_FOUND;
                if (temp_conn) {
                    xSemaphoreTake(g_i2c_a_mtx, portMAX_DELAY);
                    tst = g_max30205.readTemperatureC(skin_c);
                    temp_conn = g_max30205.isConnected();
                    xSemaphoreGive(g_i2c_a_mtx);
                }

                g_temp_proc.setDisconnected(!temp_conn);
                if (tst == hw2_drivers::DriverStatus::OK) {
                    g_temp_proc.pushSample(skin_c);
                }
            }

            // 3b. Periodic DS3231 RTC verification (every 60 s)
            ++last_rtc_poll_s;
            if (last_rtc_poll_s >= 60) {
                last_rtc_poll_s = 0;
                int64_t rtc_ep = 0;
                bool osf       = true;
                xSemaphoreTake(g_i2c_b_mtx, portMAX_DELAY);
                const auto rst = g_ds3231.readUtcEpoch(rtc_ep, osf);
                xSemaphoreGive(g_i2c_b_mtx);
                if (rst == hw2_drivers::DriverStatus::OK && rtc_ep > 946684800LL) {
                    AppState::instance().setTimeFromRtc(rtc_ep, osf);
                }
            }

            // 3c. Auto-recover faulted I2C buses every 5 seconds without crashing
            if (t_acq_start - last_bus_recov_ms >= 5000) {
                last_bus_recov_ms = t_acq_start;
                if (is_monitoring && (!g_max30102.isConnected() || !g_max30205.isConnected())) {
                    initI2cBusA(true, true);
                }
                if (!g_mpu6050.isConnected()) {
                    // Retry the IMU address without resetting the optical bus.
                    xSemaphoreTake(g_i2c_a_mtx, portMAX_DELAY);
                    const auto st_mpu = g_mpu6050.begin();
                    xSemaphoreGive(g_i2c_a_mtx);
                    StateLock lock(AppState::instance().mutex());
                    AppState::instance().sensors.mpu6050 = (st_mpu == hw2_drivers::DriverStatus::OK)
                        ? hw2::SensorHealth::OK : hw2::SensorHealth::MISSING;
                }
                if (!g_ds3231.isConnected()) {
                    initI2cBusB(true, is_monitoring);
                }
            }

            // 3d. Battery voltage & % on ADC1 GPIO35
            const hw2_drivers::BatteryReading batt = g_battery_mon.sample();

            // 3e. Evaluate 1 Hz DSP processors
            const hw2::MotionResult mot_res = g_motion_proc.evaluate1Hz(1.0f, is_monitoring, false);
            hw2::PpgResult ppg_res{};
            hw2::SkinTempResult temp_res{};
            if (is_monitoring) {
                ppg_res  = g_ppg_proc.evaluate1Hz(1.0f, mot_res.enmo_mg, mot_res.gyro_dps);
                temp_res = g_temp_proc.evaluate1Hz(1.0f);
            }

            AppState& st = AppState::instance();
            const int64_t now_epoch_s = st.nowUtcSeconds();
            std::string dev_id, sess_id;
            uint8_t low_batt_thresh = 20;
            uint32_t live_iv_ms     = 1000;
            {
                StateLock lock(st.mutex());
                dev_id          = st.device_id;
                sess_id         = st.session_id;
                low_batt_thresh = st.config.low_battery_pct;
                live_iv_ms      = st.config.live_interval_ms;
                g_alert_engine.setSafetyNet(st.config.safety_net);
                g_alert_engine.setBaseline(st.baseline);
            }

            // 3f. Handle Fall-Suspected RED & Inactivity AMBER & Low-Battery AMBER system alerts
            std::vector<hw2::AlertEvent> extra_events;
            if (mot_res.fall_prompt_active && mot_res.fall_prompt_remaining_s == 30) {
                requestPlayTonePattern(static_cast<uint8_t>(TonePattern::AMBER));
            }
            if (mot_res.emit_fall_suspected_red) {
                g_alert_engine.setExternalSystemAlert(hw2::AlertLevel::RED);
                hw2::AlertEvent fev{};
                fev.t_s             = monotonic_sec;
                fev.alert_id        = hw2::formatAlertId(dev_id, now_epoch_s, hw2::MetricId::MOTION,
                                                         static_cast<uint16_t>(esp_random() & 0xFFFFU));
                fev.kind            = hw2::AlertKind::RAISED;
                fev.metric          = hw2::MetricId::MOTION;
                fev.level           = hw2::AlertLevel::RED;
                fev.previous_level  = hw2::AlertLevel::GREEN;
                fev.activity        = mot_res.activity;
                fev.quality         = hw2::Quality::GOOD;
                fev.rule            = "fall_suspected";
                fev.reason          = "High-g impact followed by 20 s stillness and unanswered 30 s prompt";
                fev.started_at_t_s  = monotonic_sec;
                fev.started_epoch_s = now_epoch_s;
                extra_events.push_back(std::move(fev));
            }
            if (mot_res.emit_inactivity_amber) {
                hw2::AlertEvent iev{};
                iev.t_s             = monotonic_sec;
                iev.alert_id        = hw2::formatAlertId(dev_id, now_epoch_s, hw2::MetricId::MOTION,
                                                         static_cast<uint16_t>(esp_random() & 0xFFFFU));
                iev.kind            = hw2::AlertKind::RAISED;
                iev.metric          = hw2::MetricId::MOTION;
                iev.level           = hw2::AlertLevel::AMBER;
                iev.previous_level  = hw2::AlertLevel::GREEN;
                iev.activity        = mot_res.activity;
                iev.quality         = hw2::Quality::GOOD;
                iev.rule            = "inactivity";
                iev.reason          = "Continuous stillness >= 30 min during active monitoring";
                iev.started_at_t_s  = monotonic_sec;
                iev.started_epoch_s = now_epoch_s;
                extra_events.push_back(std::move(iev));
            }
            if (batt.valid && batt.pct <= low_batt_thresh && !batt.charging && !low_batt_alert_active) {
                low_batt_alert_active = true;
                low_batt_alr_id = hw2::formatAlertId(dev_id, now_epoch_s, hw2::MetricId::SYSTEM,
                                                     static_cast<uint16_t>(esp_random() & 0xFFFFU));
                hw2::AlertEvent bev{};
                bev.t_s             = monotonic_sec;
                bev.alert_id        = low_batt_alr_id;
                bev.kind            = hw2::AlertKind::RAISED;
                bev.metric          = hw2::MetricId::SYSTEM;
                bev.level           = hw2::AlertLevel::AMBER;
                bev.previous_level  = hw2::AlertLevel::GREEN;
                bev.value           = static_cast<double>(batt.pct);
                bev.activity        = mot_res.activity;
                bev.quality         = hw2::Quality::GOOD;
                bev.rule            = "low_battery";
                bev.reason          = "Battery charge dropped to or below low_battery_pct threshold";
                bev.started_at_t_s  = monotonic_sec;
                bev.started_epoch_s = now_epoch_s;
                extra_events.push_back(std::move(bev));
            } else if (low_batt_alert_active && (!batt.valid || batt.charging || batt.pct > low_batt_thresh + 5)) {
                low_batt_alert_active = false;
                hw2::AlertEvent bev{};
                bev.t_s             = monotonic_sec;
                bev.alert_id        = low_batt_alr_id;
                bev.kind            = hw2::AlertKind::RESOLVED;
                bev.metric          = hw2::MetricId::SYSTEM;
                bev.level           = hw2::AlertLevel::GREEN;
                bev.previous_level  = hw2::AlertLevel::AMBER;
                bev.value           = static_cast<double>(batt.pct);
                bev.activity        = mot_res.activity;
                bev.quality         = hw2::Quality::GOOD;
                bev.rule            = "low_battery";
                bev.reason          = "Battery recharged above threshold";
                bev.started_at_t_s  = monotonic_sec;
                bev.started_epoch_s = now_epoch_s;
                extra_events.push_back(std::move(bev));
            }

            // 3g. Normative 1-Hz AlertEngine evaluation
            hw2::AlertTickInput tick_in{};
            tick_in.t_s        = monotonic_sec++;
            tick_in.epoch_s    = now_epoch_s;
            tick_in.dt_s       = 1.0;
            tick_in.monitoring = is_monitoring;
            tick_in.activity   = mot_res.activity;
            tick_in.hr.value   = ppg_res.hr_bpm.has_value()
                                     ? std::optional<double>(*ppg_res.hr_bpm) : std::nullopt;
            tick_in.hr.quality = is_monitoring ? ppg_res.hr_quality : hw2::Quality::DISCONNECTED;
            tick_in.spo2.value = ppg_res.spo2_pct.has_value()
                                     ? std::optional<double>(*ppg_res.spo2_pct) : std::nullopt;
            tick_in.spo2.quality = is_monitoring ? ppg_res.spo2_quality : hw2::Quality::DISCONNECTED;
            tick_in.temp.value = temp_res.temp_c.has_value()
                                     ? std::optional<double>(*temp_res.temp_c) : std::nullopt;
            tick_in.temp.quality = is_monitoring ? temp_res.quality : hw2::Quality::DISCONNECTED;

            hw2::AlertTickOutput alert_out = g_alert_engine.tick(
                tick_in, static_cast<uint16_t>(esp_random() & 0xFFFFU));
            for (auto& ex : extra_events) {
                alert_out.events.push_back(std::move(ex));
            }

            const uint32_t acq_elapsed_ms = millis() - t_acq_start;

            // 3h. Publish snapshot into AppState & tick offline RTC reminders
            std::vector<hw2::ReminderEventOut> fired_reminders;
            {
                StateLock lock(st.mutex());
                st.ppg                 = ppg_res;
                st.temp                = temp_res;
                st.motion              = mot_res;
                st.battery             = batt;
                st.acq_lat_ms          = acq_elapsed_ms;
                st.last_sensor_tick_ms = millis();

                st.sensors.max30102 = g_max30102.isConnected() ? hw2::SensorHealth::OK : hw2::SensorHealth::MISSING;
                st.sensors.max30205 = g_max30205.isConnected() ? hw2::SensorHealth::OK : hw2::SensorHealth::MISSING;
                st.sensors.mpu6050  = g_mpu6050.isConnected()  ? hw2::SensorHealth::OK : hw2::SensorHealth::MISSING;
                st.sensors.ds3231   = g_ds3231.isConnected()   ? hw2::SensorHealth::OK : hw2::SensorHealth::MISSING;

                if (is_monitoring) {
                    ++st.session_samples;
                    st.alerts = alert_out;
                    // Push smooth IR waveform point at least once if not pushed during sub-ticks
                    st.pushWaveformPoint(ppg_res.latest_filtered_ir);
                } else {
                    st.alerts.overall = hw2::AlertLevel::UNRELIABLE;
                }

                if (st.timeSource() != hw2::TimeSource::UPTIME) {
                    fired_reminders = st.reminders.tick(now_epoch_s, esp_random(), esp_random());
                }
            }

            // 3i. Enqueue reliable alert events & trigger audio alert chimes
            bool play_red_tone   = false;
            bool play_amber_tone = false;
            for (const auto& ev : alert_out.events) {
                CommsManager::instance().enqueueAlertEvent(ev, is_monitoring ? sess_id : "");
                if (ev.kind == hw2::AlertKind::RAISED || ev.kind == hw2::AlertKind::ESCALATED) {
                    if (ev.level == hw2::AlertLevel::RED)        play_red_tone   = true;
                    else if (ev.level == hw2::AlertLevel::AMBER) play_amber_tone = true;
                }
            }
            if (play_red_tone)        requestPlayTonePattern(static_cast<uint8_t>(TonePattern::RED));
            else if (play_amber_tone) requestPlayTonePattern(static_cast<uint8_t>(TonePattern::AMBER));

            // 3j. Enqueue fired offline RTC reminder events
            if (!fired_reminders.empty()) {
                requestPlayTonePattern(static_cast<uint8_t>(TonePattern::REMINDER));
            }
            if (!fired_reminders.empty()) {
                for (const auto& rev : fired_reminders) {
                    requestQueueReminderEvent(rev);
                }
            }

            // 3k. Schedule non-blocking vitals.live uplink on Core 0
            if (is_monitoring && (millis() - last_live_pub_ms >= live_iv_ms)) {
                last_live_pub_ms = millis();
                DispatchItem di{};
                di.type = DispatchType::PUBLISH_LIVE;
                xQueueSend(g_dispatch_q, &di, 0);
            }
        }

        vTaskDelayUntil(&last_wake, pdMS_TO_TICKS(20));
    }
}

}  // namespace

// ============================================================================
// Cross-Task Non-Blocking Request Implementations (Declared in app_state.h)
// ============================================================================

void requestStartMonitoring() {
    if (!g_sensor_cmd_q) return;
    SensorCmd cmd{SensorCmdType::START_MONITORING, 0};
    if (xQueueSend(g_sensor_cmd_q, &cmd, 0) == pdTRUE) {
        UiManager::instance().requestMonitoringPreview(true);
    }
}

void requestStopMonitoring() {
    if (!g_sensor_cmd_q) return;
    SensorCmd cmd{SensorCmdType::STOP_MONITORING, 0};
    if (xQueueSend(g_sensor_cmd_q, &cmd, 0) == pdTRUE) {
        UiManager::instance().requestMonitoringPreview(false);
    }
}

void requestDismissFallPrompt() {
    if (!g_sensor_cmd_q) return;
    SensorCmd cmd{SensorCmdType::DISMISS_FALL_PROMPT, 0};
    xQueueSend(g_sensor_cmd_q, &cmd, 0);
}

bool requestSyncRtcEpoch(int64_t epoch_s) {
    if (!g_sensor_cmd_q || epoch_s < 946684800LL) return false;
    SensorCmd cmd{SensorCmdType::SYNC_RTC_EPOCH, epoch_s};
    return xQueueSend(g_sensor_cmd_q, &cmd, 0) == pdTRUE;
}

void requestSendAssistantText(const std::string& question, bool want_audio) {
    if (!g_dispatch_q || question.empty()) return;
    DispatchItem di{};
    di.type       = DispatchType::ASSISTANT_TEXT;
    di.want_audio = want_audio;
    std::snprintf(di.text, sizeof(di.text), "%s", question.c_str());
    xQueueSend(g_dispatch_q, &di, 0);
}

void requestReadAloudUrl(const std::string& audio_url) {
    AudioManager::instance().enqueuePlayUrl(audio_url);
}

void requestStartPushToTalk() {
    AudioManager::instance().startPushToTalk();
}

void requestStopPushToTalk() {
    AudioManager::instance().stopPushToTalk();
}

void requestPlayTonePattern(uint8_t pattern_id) {
    AudioManager::instance().enqueueTonePattern(pattern_id);
}

void requestSosHoldStart(hw2::SosTrigger trigger) {
    if (!g_sos_cmd_q) return;
    SosCmd cmd{SosCmdType::HOLD_START, trigger};
    xQueueSend(g_sos_cmd_q, &cmd, 0);
    if (g_sos_task_handle) xTaskNotifyGive(g_sos_task_handle);
}

void requestSosHoldRelease() {
    if (!g_sos_cmd_q) return;
    SosCmd cmd{SosCmdType::HOLD_RELEASE, hw2::SosTrigger::TOUCH};
    xQueueSend(g_sos_cmd_q, &cmd, 0);
    if (g_sos_task_handle) xTaskNotifyGive(g_sos_task_handle);
}

void requestTriggerSosCountdown(hw2::SosTrigger trigger) {
    if (!g_sos_cmd_q) return;
    SosCmd cmd{SosCmdType::START_COUNTDOWN, trigger};
    xQueueSend(g_sos_cmd_q, &cmd, 0);
    if (g_sos_task_handle) xTaskNotifyGive(g_sos_task_handle);
}

void requestCancelOrRequestCancelSos() {
    if (!g_sos_cmd_q) return;
    SosCmd cmd{SosCmdType::CANCEL_OR_REQ, hw2::SosTrigger::TOUCH};
    xQueueSend(g_sos_cmd_q, &cmd, 0);
    if (g_sos_task_handle) xTaskNotifyGive(g_sos_task_handle);
}

void requestSaveProvisioning() {
    if (!g_dispatch_q) return;
    DispatchItem di{};
    di.type = DispatchType::SAVE_PROVISIONING;
    xQueueSend(g_dispatch_q, &di, 0);
}

void requestPersistReminders() {
    StorageManager::instance().markRemindersDirty();
}

void requestQueueReminderEvent(const hw2::ReminderEventOut& ev) {
    if (!g_dispatch_q || !g_reminder_ev_mtx) return;
    xSemaphoreTake(g_reminder_ev_mtx, portMAX_DELAY);
    if (g_reminder_ev_q.size() >= 32) {
        g_reminder_ev_q.pop_front();
    }
    g_reminder_ev_q.push_back(ev);
    xSemaphoreGive(g_reminder_ev_mtx);

    DispatchItem di{};
    di.type = DispatchType::REMINDER_EVENT;
    xQueueSend(g_dispatch_q, &di, 0);
}

// ============================================================================
// Thread-Safe Hardware Diagnostic Printers (Invoked by SerialConsole)
// ============================================================================

void printI2cBusScan(Stream& out) {
    out.println("\n--- I2C Bus Scans ---");

    xSemaphoreTake(g_i2c_a_mtx, portMAX_DELAY);
    const auto found_a = hw2_drivers::i2cScanBus(Wire);
    xSemaphoreGive(g_i2c_a_mtx);

    out.printf("  Wire (SDA=%d SCL=%d @ %luHz): %u device(s)\n",
               hw2_cfg::kPinI2cASda, hw2_cfg::kPinI2cAScl,
               static_cast<unsigned long>(hw2_cfg::kI2cAFreqHz),
               static_cast<unsigned>(found_a.size()));
    for (uint8_t a : found_a) {
        const char* hint = (a == 0x57) ? "MAX30102 PPG" :
                           (a == 0x68) ? "MPU6050 IMU (AD0=GND)" :
                           (a >= 0x48 && a <= 0x4F) ? "MAX30205 Skin Temp" : "Unknown";
        out.printf("    -> 0x%02X (%s)\n", a, hint);
    }

    xSemaphoreTake(g_i2c_b_mtx, portMAX_DELAY);
    const auto found_b = hw2_drivers::i2cScanBus(Wire1);
    xSemaphoreGive(g_i2c_b_mtx);

    out.printf("  Wire1 (SDA=%d SCL=%d @ %luHz): %u device(s)\n",
               hw2_cfg::kPinI2cBSda, hw2_cfg::kPinI2cBScl,
               static_cast<unsigned long>(hw2_cfg::kI2cBFreqHz),
               static_cast<unsigned>(found_b.size()));
    for (uint8_t a : found_b) {
        const char* hint = (a == 0x68) ? "DS3231 RTC" :
                           (a == 0x57) ? "AT24C32 EEPROM (RTC board)" : "Unknown";
        out.printf("    -> 0x%02X (%s)\n", a, hint);
    }
}

void printSensorHardwareDiag(Stream& out) {
    out.println("\n--- Biomedical & Inertial Sensor Diagnostics ---");

    xSemaphoreTake(g_i2c_a_mtx, portMAX_DELAY);
    g_max30102.checkPresence();
    g_max30205.checkPresence();
    float die_c = 0.0f;
    g_max30102.readDieTemperatureC(die_c);
    const bool m102_ok   = g_max30102.isConnected();
    const uint8_t pid    = g_max30102.partId();
    const uint8_t rid    = g_max30102.revisionId();
    const uint32_t e102  = g_max30102.errorCount();
    const auto s102      = g_max30102.lastStatus();
    const bool m205_ok   = g_max30205.isConnected();
    const uint8_t a205   = g_max30205.address();
    const uint32_t e205  = g_max30205.errorCount();
    const auto s205      = g_max30205.lastStatus();
    g_mpu6050.checkPresence();
    const bool mpu_ok    = g_mpu6050.isConnected();
    const uint8_t wai    = g_mpu6050.whoAmI();
    const uint32_t empu  = g_mpu6050.errorCount();
    const auto smpu      = g_mpu6050.lastStatus();
    xSemaphoreGive(g_i2c_a_mtx);

    xSemaphoreTake(g_i2c_b_mtx, portMAX_DELAY);
    g_ds3231.checkPresence();
    float tcxo_c = 0.0f;
    g_ds3231.readTcxoTempC(tcxo_c);
    const bool rtc_ok    = g_ds3231.isConnected();
    const bool osf       = g_ds3231.oscillatorStopped();
    const uint32_t ertc  = g_ds3231.errorCount();
    const auto srtc      = g_ds3231.lastStatus();
    xSemaphoreGive(g_i2c_b_mtx);

    out.printf("  MAX30102 (0x57 GPIO32/33) : %s | PART_ID=0x%02X (exp 0x15) REV=0x%02X | die=%.1fC | errs=%u (%s)\n",
               m102_ok ? "OK" : "FAIL", pid, rid, die_c, e102, hw2_drivers::toString(s102));
    out.printf("  MAX30205 (0x%02X GPIO32/33) : %s | errs=%u (%s)\n",
               a205, m205_ok ? "OK" : "FAIL", e205, hw2_drivers::toString(s205));
    out.printf("  MPU6050  (0x68 GPIO32/33) : %s | WHO_AM_I=0x%02X (exp 0x68) | errs=%u (%s)\n",
               mpu_ok ? "OK" : "FAIL", wai, empu, hw2_drivers::toString(smpu));
    out.printf("  DS3231   (0x68 GPIO25/26) : %s | OSF=%d | TCXO=%.2fC | errs=%u (%s)\n",
               rtc_ok ? "OK" : "FAIL", osf ? 1 : 0, tcxo_c, ertc, hw2_drivers::toString(srtc));

    AppState& st = AppState::instance();
    StateLock lock(st.mutex());
    out.printf("  PPG Snapshot         : HR=%.1f (%s) | SpO2=%.1f%% [calibrated=false] (%s) | PI=%.2f%% IR_DC=%.0f\n",
               st.ppg.hr_bpm.value_or(-1.0f), hw2::toString(st.ppg.hr_quality),
               st.ppg.spo2_pct.value_or(-1.0f), hw2::toString(st.ppg.spo2_quality),
               st.ppg.pi_pct, st.ppg.ir_dc);
    out.printf("  Skin Temp Snapshot   : %.2f C [site=skin] (%s)\n",
               st.temp.temp_c.value_or(-1.0f), hw2::toString(st.temp.quality));
    out.printf("  Motion Snapshot      : act=%s | ENMO=%.1f mg | |gyro|=%.1f dps | X/Y/Z=%.1f/%.1f/%.1f | P=%.1f R=%.1f (ref=%s)\n",
               hw2::toString(st.motion.activity), st.motion.enmo_mg, st.motion.gyro_dps,
               st.motion.gyro_x_dps, st.motion.gyro_y_dps, st.motion.gyro_z_dps,
               st.motion.pitch_deg, st.motion.roll_deg, st.motion.orientation_ref);
    out.printf("  Battery (GPIO35)     : valid=%d | %u mV | %u%% | charging=%d\n",
               st.battery.valid ? 1 : 0, st.battery.mv, st.battery.pct, st.battery.charging ? 1 : 0);
}

void startAllRtosSubsystems() {
    g_i2c_a_mtx       = xSemaphoreCreateMutex();
    g_i2c_b_mtx       = xSemaphoreCreateMutex();
    g_reminder_ev_mtx = xSemaphoreCreateMutex();
    g_sos_cmd_q       = xQueueCreate(16, sizeof(SosCmd));
    g_sensor_cmd_q    = xQueueCreate(16, sizeof(SensorCmd));
    g_dispatch_q      = xQueueCreate(24, sizeof(DispatchItem));

    AppState::instance().initIdentity();
    StorageManager::instance().begin();
    AudioManager::instance().begin();
    CommsManager::instance().begin();
    UiManager::instance().begin();
    SerialConsole::instance().begin();

    // Launch pinned FreeRTOS tasks in priority order
    xTaskCreatePinnedToCore(sosTaskEntry, "SOSTask", 4096, nullptr,
                            hw2_cfg::kPrioSosTask, &g_sos_task_handle, hw2_cfg::kCoreApp);

    xTaskCreatePinnedToCore(sensorTaskEntry, "SensorTask", 8192, nullptr,
                            hw2_cfg::kPrioSensorTask, &g_sensor_task_handle, hw2_cfg::kCoreApp);

    xTaskCreatePinnedToCore(dispatchTaskEntry, "DispatchTask", 6144, nullptr,
                            hw2_cfg::kPrioStorageTask, nullptr, hw2_cfg::kCoreComms);

    AudioManager::instance().startTask();
    UiManager::instance().startTask();
    StorageManager::instance().startTask();
    CommsManager::instance().startTask();
}

}  // namespace hw2_app

void setup() {
    Serial.begin(115200);
    delay(50);
    pinMode(hw2_cfg::kPinBootPttButton, INPUT_PULLUP);
    hw2_app::startAllRtosSubsystems();
}

void loop() {
    // Low-priority Core 1 background loop: UART CLI and BOOT-button controls.
    hw2_app::SerialConsole::instance().poll();

    // A short BOOT-button tap starts monitoring; holding it starts Push-to-Talk.
    // GPIO0 is a strap pin, so ignore it during the initial boot window.
    if (millis() > 3000) {
        static bool s_ptt_btn_down = false;
        static bool s_ptt_started = false;
        static uint32_t s_ptt_pressed_at = 0;
        const bool now_down = (digitalRead(hw2_cfg::kPinBootPttButton) == LOW);
        if (now_down != s_ptt_btn_down) {
            delay(25);
            if ((digitalRead(hw2_cfg::kPinBootPttButton) == LOW) == now_down) {
                s_ptt_btn_down = now_down;
                if (now_down) {
                    s_ptt_pressed_at = millis();
                    s_ptt_started = false;
                } else if (s_ptt_started) {
                    hw2_app::requestStopPushToTalk();
                    s_ptt_started = false;
                } else {
                    bool monitoring = false;
                    {
                        hw2_app::AppState& state = hw2_app::AppState::instance();
                        hw2_app::StateLock lock(state.mutex());
                        monitoring = state.monitoring;
                    }
                    if (!monitoring) hw2_app::requestStartMonitoring();
                }
            }
        }
        if (s_ptt_btn_down && !s_ptt_started && millis() - s_ptt_pressed_at >= 600) {
            hw2_app::requestStartPushToTalk();
            s_ptt_started = true;
        }
    }

    vTaskDelay(pdMS_TO_TICKS(25));
}
