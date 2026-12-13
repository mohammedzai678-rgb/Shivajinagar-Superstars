#include "transport.h"

#include <Arduino.h>
#include <ArduinoJson.h>
#include <HTTPClient.h>
#include <NimBLEDevice.h>
#include <PubSubClient.h>
#include <WiFi.h>
#include <time.h>

#include <atomic>

#include "app_state.h"
#include "audio_manager.h"
#include "storage_manager.h"
#include "ui_manager.h"

namespace hw2_app {

namespace {

WiFiClient g_wifi_mqtt_client;
PubSubClient g_mqtt(g_wifi_mqtt_client);

constexpr const char* kBleServiceUuid = "6E400001-B5A3-F393-E0A9-E50E24DCCA9E";
constexpr const char* kBleRxCharUuid  = "6E400002-B5A3-F393-E0A9-E50E24DCCA9E";
constexpr const char* kBleTxCharUuid  = "6E400003-B5A3-F393-E0A9-E50E24DCCA9E";
constexpr bool kEnableBleTransport = true;

class BleGattTransport : public ITransport,
                         public NimBLEServerCallbacks,
                         public NimBLECharacteristicCallbacks {
public:
    const char* name() const override { return "ble"; }

    void begin(const std::string& device_name) {
        if (started_) return;
        rx_mtx_ = xSemaphoreCreateMutex();

        NimBLEDevice::init(device_name);
        NimBLEDevice::setMTU(517);
        NimBLEDevice::setPower(ESP_PWR_LVL_P9);

        server_ = NimBLEDevice::createServer();
        server_->setCallbacks(this);
        server_->advertiseOnDisconnect(true);

        NimBLEService* svc = server_->createService(kBleServiceUuid);
        tx_char_ = svc->createCharacteristic(kBleTxCharUuid, NIMBLE_PROPERTY::NOTIFY);
        rx_char_ = svc->createCharacteristic(
            kBleRxCharUuid,
            NIMBLE_PROPERTY::WRITE | NIMBLE_PROPERTY::WRITE_NR);
        rx_char_->setCallbacks(this);

        svc->start();

        NimBLEAdvertising* adv = NimBLEDevice::getAdvertising();
        adv->addServiceUUID(kBleServiceUuid);
        adv->setScanResponse(true);
        adv->setMinPreferred(0x06);
        adv->setMaxPreferred(0x12);
        adv->start();
        started_ = true;
    }

    bool isConnected() override {
        return started_ && client_connected_.load();
    }

    void onConnect(NimBLEServer* pServer, ble_gap_conn_desc* desc) override {
        if (desc) {
            conn_handle_.store(desc->conn_handle);
            if (pServer) {
                pServer->updateConnParams(desc->conn_handle, 12, 24, 0, 200);
            }
        }
        client_connected_.store(true);
        just_connected_.store(true);
    }

    void onDisconnect(NimBLEServer* /*pServer*/) override {
        client_connected_.store(false);
        NimBLEDevice::startAdvertising();
    }

    void onWrite(NimBLECharacteristic* pChar) override {
        if (!pChar || !rx_mtx_) return;
        const std::string val = pChar->getValue();
        if (val.empty()) return;

        xSemaphoreTake(rx_mtx_, portMAX_DELAY);
        if (rx_buf_.size() + val.size() > 8192) {
            rx_buf_.clear();
        }
        rx_buf_.append(val);
        xSemaphoreGive(rx_mtx_);
    }

    void poll() override {
        if (!started_) return;
        if (just_connected_.exchange(false)) {
            CommsManager::instance().onBleConnected();
        }
        if (!rx_mtx_) return;

        while (true) {
            std::string line;
            xSemaphoreTake(rx_mtx_, portMAX_DELAY);
            const size_t nl = rx_buf_.find('\n');
            if (nl != std::string::npos) {
                line = rx_buf_.substr(0, nl);
                rx_buf_.erase(0, nl + 1);
            }
            xSemaphoreGive(rx_mtx_);

            if (line.empty()) break;
            if (line.back() == '\r') line.pop_back();
            const size_t sp = line.find(' ');
            if (sp != std::string::npos && sp + 1 < line.size()) {
                const std::string suffix = line.substr(0, sp);
                const char* json_ptr = line.data() + sp + 1;
                const size_t json_len = line.size() - (sp + 1);
                CommsManager::instance().handleDownlink(
                    suffix.c_str(),
                    reinterpret_cast<const uint8_t*>(json_ptr),
                    json_len);
            }
        }
    }

    bool publishEnvelope(const char* /*topic_suffix*/,
                         const std::string& envelope_json,
                         bool /*retained*/) override {
        if (!isConnected() || !tx_char_ || envelope_json.size() > hw2_cfg::kMqttBufferSize) {
            return false;
        }
        std::string frame = envelope_json;
        frame.push_back('\n');

        const uint16_t peer_mtu = server_ ? server_->getPeerMTU(conn_handle_.load()) : 23;
        const size_t max_chunk = (peer_mtu > 26) ? std::min<size_t>(220, peer_mtu - 3) : 20;

        size_t offset = 0;
        while (offset < frame.size()) {
            if (!client_connected_.load()) return false;
            const size_t n = std::min<size_t>(max_chunk, frame.size() - offset);
            tx_char_->setValue(reinterpret_cast<const uint8_t*>(frame.data() + offset), n);
            tx_char_->notify();
            offset += n;
            if (offset < frame.size()) {
                vTaskDelay(pdMS_TO_TICKS(6));
            }
        }
        return true;
    }

private:
    bool started_                    = false;
    NimBLEServer* server_            = nullptr;
    NimBLECharacteristic* tx_char_   = nullptr;
    NimBLECharacteristic* rx_char_   = nullptr;
    SemaphoreHandle_t rx_mtx_        = nullptr;
    std::string rx_buf_;
    std::atomic<uint16_t> conn_handle_{0};
    std::atomic<bool> client_connected_{false};
    std::atomic<bool> just_connected_{false};
};

BleGattTransport g_ble_transport;

// Builds standard protocol envelope header fields (PROTOCOL.md §4)
uint32_t populateEnvelopeHeader(JsonDocument& doc,
                                const char* type_str,
                                std::string& out_msg_id) {
    AppState& st = AppState::instance();
    uint32_t seq = 0;
    std::string dev_id;
    std::string ast_id;
    {
        StateLock lock(st.mutex());
        seq        = st.seq_gen.nextSeq();
        out_msg_id = st.seq_gen.formatMsgId(seq);
        dev_id     = st.device_id;
        ast_id     = st.config.astronaut_id;
    }

    doc["v"]         = 1;
    doc["type"]      = type_str;
    doc["msg_id"]    = out_msg_id;
    doc["seq"]       = seq;
    doc["device_id"] = dev_id;
    if (ast_id.empty()) {
        doc["astronaut_id"] = nullptr;
    } else {
        doc["astronaut_id"] = ast_id;
    }
    doc["ts_utc"]   = st.nowIso8601Utc();
    doc["ts_ms"]    = static_cast<uint64_t>(millis());
    doc["time_src"] = hw2::toString(st.timeSource());
    doc["source"]   = "device";
    return seq;
}

class MqttWifiTransport : public ITransport {
public:
    const char* name() const override { return "wifi"; }
    bool isConnected() override {
        return (WiFi.status() == WL_CONNECTED) && g_mqtt.connected();
    }
    void poll() override {
        if (g_mqtt.connected()) {
            g_mqtt.loop();
        }
    }
    bool publishEnvelope(const char* topic_suffix,
                         const std::string& envelope_json,
                         bool retained) override {
        if (!isConnected() || envelope_json.size() > hw2_cfg::kMqttBufferSize) {
            return false;
        }
        std::string full_topic;
        {
            AppState& st = AppState::instance();
            StateLock lock(st.mutex());
            full_topic = "hw2/v1/devices/" + st.device_id + "/" + topic_suffix;
        }
        return g_mqtt.publish(full_topic.c_str(),
                              reinterpret_cast<const uint8_t*>(envelope_json.data()),
                              static_cast<unsigned int>(envelope_json.size()),
                              retained);
    }
};

MqttWifiTransport g_mqtt_transport;

}  // namespace

CommsManager& CommsManager::instance() {
    static CommsManager s_inst;
    return s_inst;
}

void CommsManager::begin() {
    WiFi.mode(WIFI_STA);
    WiFi.setSleep(true);  // Required for ESP32 shared 2.4 GHz Wi-Fi + BLE RF coexistence
    WiFi.setAutoReconnect(false);
    g_wifi_mqtt_client.setTimeout(1);
    g_mqtt.setBufferSize(hw2_cfg::kMqttBufferSize);
    g_mqtt.setKeepAlive(30);
    g_mqtt.setSocketTimeout(2);
    g_mqtt.setCallback([](char* topic, byte* payload, unsigned int length) {
        // Strip "hw2/v1/devices/{device_id}/" prefix to extract suffix (e.g. "down/config")
        const char* p = std::strstr(topic, "/down/");
        if (p) {
            CommsManager::instance().handleDownlink(p + 1, payload, length);
        }
    });
    // NimBLE exposes the live telemetry characteristic used by the dashboard.
    // MQTT/HTTP remain the authenticated path to the base station when available.
    if constexpr (kEnableBleTransport) {
        g_ble_transport.begin(AppState::instance().device_id);
    }
}

void CommsManager::onBleConnected() {
    publishSyncRequest();
    publishDeviceStatus(true);
}

void CommsManager::startTask() {
    xTaskCreatePinnedToCore(taskEntry, "CommsTask", 8192, this,
                            hw2_cfg::kPrioCommsTask, nullptr, hw2_cfg::kCoreComms);
}

void CommsManager::taskEntry(void* arg) {
    static_cast<CommsManager*>(arg)->taskLoop();
}

void CommsManager::taskLoop() {
    uint32_t last_heartbeat_ms  = 0;
    uint32_t last_hist_flush_ms = 0;
    uint32_t last_http_sync_ms  = 0;

    while (true) {
        ensureWifi();
        ensureMqtt();
        ensureNtp();

        g_mqtt_transport.poll();
        g_ble_transport.poll();

        const uint32_t now_ms = millis();
        uint32_t hb_interval_ms = 30000;
        uint32_t hist_interval_ms = 60000;
        bool http_fallback = false;
        {
            AppState& st = AppState::instance();
            StateLock lock(st.mutex());
            hb_interval_ms        = st.config.heartbeat_s * 1000;
            hist_interval_ms      = st.config.history_batch_s * 1000;
            st.link.wifi_connected = (WiFi.status() == WL_CONNECTED);
            st.link.mqtt_connected = g_mqtt.connected();
            st.link.ble_connected  = g_ble_transport.isConnected();
            st.link.rssi           = st.link.wifi_connected ? WiFi.RSSI() : -100;
            http_fallback          = st.link.wifi_connected && !st.link.mqtt_connected &&
                                     !st.prov.api_base_url.empty() && !st.prov.device_token.empty();
            st.link.http_fallback_mode = http_fallback;
        }

        // Periodic HTTP sync fallback when MQTT broker is unreachable
        if (http_fallback && (now_ms - last_http_sync_ms >= 5000)) {
            last_http_sync_ms = now_ms;
            pollHttpSync();
        }

        // Drain persistent outbox (SOS-first, exponential backoff)
        drainOutboxStep();

        // Batch history every history_batch_s (60 s default)
        if (now_ms - last_hist_flush_ms >= hist_interval_ms) {
            last_hist_flush_ms = now_ms;
            flushHistoryBatches();
        }

        // Heartbeat device.status every 30 s
        if (now_ms - last_heartbeat_ms >= hb_interval_ms) {
            last_heartbeat_ms = now_ms;
            publishDeviceStatus(true);
        }

        checkAssistantTimeout();
        vTaskDelay(pdMS_TO_TICKS(50));
    }
}

void CommsManager::ensureWifi() {
    static uint32_t s_last_attempt_ms = 0;
    static bool s_connecting          = false;
    if (WiFi.status() == WL_CONNECTED) {
        s_connecting = false;
        return;
    }

    const uint32_t now = millis();
    // Stop lingering background Wi-Fi channel scans after 6.5 s if AP failed so BLE stays smooth
    if (s_connecting && (now - s_last_attempt_ms) >= 6500) {
        WiFi.disconnect(false, false);
        s_connecting = false;
    }

    std::string ssid, user, pass;
    {
        AppState& st = AppState::instance();
        StateLock lock(st.mutex());
        ssid = st.prov.wifi_ssid;
        user = st.prov.wifi_user;
        pass = st.prov.wifi_pass;
    }
    if (ssid.empty()) return;

    const uint32_t retry_ms = g_ble_transport.isConnected() ? 45000U : 12000U;
    if (s_last_attempt_ms != 0 && (now - s_last_attempt_ms) < retry_ms) {
        return;
    }
    s_last_attempt_ms = now;
    s_connecting      = true;
    if (!user.empty()) {
        WiFi.begin(ssid.c_str(), WPA2_AUTH_PEAP, user.c_str(), user.c_str(), pass.c_str());
    } else if (pass.empty()) {
        WiFi.begin(ssid.c_str());
    } else {
        WiFi.begin(ssid.c_str(), pass.c_str());
    }
}

void CommsManager::ensureMqtt() {
    static uint32_t s_last_try_ms = 0;
    static uint32_t s_backoff_ms  = 1000;

    if (WiFi.status() != WL_CONNECTED || g_mqtt.connected()) {
        if (g_mqtt.connected()) s_backoff_ms = 1000;
        return;
    }

    std::string host, dev_id, token;
    uint16_t port = 1883;
    {
        AppState& st = AppState::instance();
        StateLock lock(st.mutex());
        host   = st.prov.mqtt_host;
        port   = st.prov.mqtt_port;
        dev_id = st.device_id;
        token  = st.prov.device_token;
    }
    if (host.empty()) return;

    const uint32_t now = millis();
    if (s_last_try_ms != 0 && (now - s_last_try_ms) < s_backoff_ms) {
        return;
    }
    s_last_try_ms = now;

    g_mqtt.setServer(host.c_str(), port);

    // PROTOCOL.md §3: LWT on .../device/status, retained, QoS 1, online:false
    const std::string lwt_topic = "hw2/v1/devices/" + dev_id + "/device/status";
    const std::string lwt_payload =
        "{\"v\":1,\"type\":\"device.status\",\"device_id\":\"" + dev_id +
        "\",\"payload\":{\"online\":false}}";

    const bool ok = g_mqtt.connect(dev_id.c_str(),
                                   dev_id.c_str(),
                                   token.c_str(),
                                   lwt_topic.c_str(),
                                   1,     // LWT QoS 1
                                   true,  // LWT retained
                                   lwt_payload.c_str());
    if (ok) {
        s_backoff_ms = 1000;
        const std::string sub_topic = "hw2/v1/devices/" + dev_id + "/down/#";
        g_mqtt.subscribe(sub_topic.c_str());

        {
            AppState& st = AppState::instance();
            StateLock lock(st.mutex());
            ++st.link.mqtt_reconnects;
        }
        // PROTOCOL.md §7.4: On reconnect publish sync.request, status, and drain outbox
        publishSyncRequest();
        publishDeviceStatus(true);
    } else {
        s_backoff_ms = std::min<uint32_t>(30000, s_backoff_ms * 2);
    }
}

void CommsManager::ensureNtp() {
    static bool s_ntp_configured = false;
    static uint32_t s_last_check = 0;

    if (WiFi.status() != WL_CONNECTED) return;
    if (!s_ntp_configured) {
        configTime(0, 0, "pool.ntp.org", "time.nist.gov");
        s_ntp_configured = true;
    }

    const uint32_t now = millis();
    if (now - s_last_check < 5000) return;
    s_last_check = now;

    AppState& st = AppState::instance();
    if (st.timeSource() == hw2::TimeSource::NTP) return;

    time_t epoch_now = 0;
    time(&epoch_now);
    if (epoch_now > 1700000000) {
        st.setTimeFromNtp(static_cast<int64_t>(epoch_now));
        requestSyncRtcEpoch(static_cast<int64_t>(epoch_now));
    }
}

bool CommsManager::sendEnvelope(const char* topic_suffix,
                                const std::string& json,
                                bool retained,
                                bool* out_permanent_reject) {
    if (out_permanent_reject) *out_permanent_reject = false;
    bool sent = false;
    if (g_mqtt_transport.isConnected()) {
        sent = g_mqtt_transport.publishEnvelope(topic_suffix, json, retained);
    }

    bool permanent_reject = false;
    if (!sent && WiFi.status() == WL_CONNECTED) {
        sent = postHttpTelemetry(json, &permanent_reject);
        if (out_permanent_reject) *out_permanent_reject = permanent_reject;
    }

    if (!sent && !permanent_reject && g_ble_transport.isConnected()) {
        sent = g_ble_transport.publishEnvelope(topic_suffix, json, retained);
    }

    if (sent) {
        AppState& st = AppState::instance();
        StateLock lock(st.mutex());
        ++st.link.tx_messages;
    }
    return sent;
}

bool CommsManager::postHttpTelemetry(const std::string& json, bool* out_permanent_reject) {
    if (out_permanent_reject) *out_permanent_reject = false;
    std::string api_url, dev_id, token;
    {
        AppState& st = AppState::instance();
        StateLock lock(st.mutex());
        api_url = st.prov.api_base_url;
        dev_id  = st.device_id;
        token   = st.prov.device_token;
    }
    if (api_url.empty() || token.empty()) return false;

    HTTPClient http;
    const std::string endpoint = api_url + "/api/v1/device/telemetry";
    if (!http.begin(endpoint.c_str())) return false;
    http.setTimeout(3500);
    http.addHeader("Content-Type", "application/json");
    const std::string auth_hdr = "Device " + dev_id + ":" + token;
    http.addHeader("Authorization", auth_hdr.c_str());

    const int code = http.POST(reinterpret_cast<uint8_t*>(const_cast<char*>(json.data())), json.size());
    bool ok = (code >= 200 && code < 300);
    String resp = http.getString();
    if (ok) {
        if (resp.length() > 0) {
            handleAckPayload(reinterpret_cast<const uint8_t*>(resp.c_str()), resp.length());
        }
    } else if (code > 0) {
        if (out_permanent_reject && (code == 400 || code == 422)) {
            *out_permanent_reject = true;
        }
        // Surface a concise server rejection in the serial console so a
        // malformed protocol message can be diagnosed from the actual board.
        static uint32_t last_http_error_log_ms = 0;
        const uint32_t now_ms = millis();
        if (last_http_error_log_ms == 0 || now_ms - last_http_error_log_ms >= 10000) {
            Serial.printf("[HTTP] telemetry rejected (%d): %.180s\n", code, resp.c_str());
            last_http_error_log_ms = now_ms;
        }
    }
    http.end();
    return ok;
}

void CommsManager::pollHttpSync() {
    std::string api_url, dev_id, token;
    {
        AppState& st = AppState::instance();
        StateLock lock(st.mutex());
        api_url = st.prov.api_base_url;
        dev_id  = st.device_id;
        token   = st.prov.device_token;
    }
    if (api_url.empty() || token.empty()) return;

    HTTPClient http;
    const std::string endpoint = api_url + "/api/v1/device/sync";
    if (!http.begin(endpoint.c_str())) return;
    http.setTimeout(4000);
    const std::string auth_hdr = "Device " + dev_id + ":" + token;
    http.addHeader("Authorization", auth_hdr.c_str());

    const int code = http.GET();
    if (code == 200) {
        String body = http.getString();
        JsonDocument doc;
        if (!deserializeJson(doc, body)) {
            auto dispatchSection = [&](const char* key, const char* suffix) {
                if (!doc[key].isNull()) {
                    JsonDocument wrap;
                    wrap["payload"] = doc[key];
                    std::string s;
                    serializeJson(wrap, s);
                    handleDownlink(suffix, reinterpret_cast<const uint8_t*>(s.data()), s.size());
                }
            };
            dispatchSection("config", "down/config");
            dispatchSection("baseline", "down/baseline");
            dispatchSection("reminders", "down/reminders");
            dispatchSection("time", "down/time");
            if (doc["messages"].is<JsonArray>()) {
                for (JsonVariant m : doc["messages"].as<JsonArray>()) {
                    if (!m.is<JsonObject>()) continue;
                    JsonDocument wrap;
                    wrap["payload"] = m;
                    std::string s;
                    serializeJson(wrap, s);
                    handleDownlink("down/message", reinterpret_cast<const uint8_t*>(s.data()), s.size());
                }
            }
        }
    }
    http.end();
}

void CommsManager::publishSyncRequest() {
    JsonDocument doc;
    std::string msg_id;
    populateEnvelopeHeader(doc, "sync.request", msg_id);
    JsonObject p = doc["payload"].to<JsonObject>();
    {
        AppState& st = AppState::instance();
        StateLock lock(st.mutex());
        p["fw_version"]       = HW2_FW_VERSION;
        p["baseline_version"] = st.baseline.version;
        p["reminders_version"] = st.reminders.serverVersion();
    }
    std::string json;
    serializeJson(doc, json);
    sendEnvelope("device/sync_request", json, false);
}

void CommsManager::drainOutboxStep() {
    const bool link_up = g_mqtt_transport.isConnected() ||
                         (WiFi.status() == WL_CONNECTED &&
                          !AppState::instance().prov.api_base_url.empty() &&
                          !AppState::instance().prov.device_token.empty()) ||
                         g_ble_transport.isConnected();
    if (!link_up) return;

    // Drain up to 3 ready items per cycle (SOS always selected first by OutboxQueue)
    for (int i = 0; i < 3; ++i) {
        hw2::OutboxRecord rec;
        const uint64_t now = millis();
        if (!StorageManager::instance().peekNextReadyOutbox(now, rec)) {
            break;
        }
        bool permanent_reject = false;
        if (sendEnvelope(rec.topic_suffix.c_str(), rec.envelope_json, false, &permanent_reject)) {
            StorageManager::instance().markOutboxSent(rec.msg_id, now);
        } else if (permanent_reject && !rec.is_sos) {
            Serial.printf("[HTTP] Dropping permanently rejected outbox item %s (%s)\n",
                          rec.msg_id.c_str(), rec.topic_suffix.c_str());
            StorageManager::instance().dropOutboxRecord(rec.msg_id);
        } else {
            // Apply exponential backoff even on failed transport attempts to prevent retry storms
            StorageManager::instance().markOutboxSent(rec.msg_id, now);
            break;
        }
    }
}

void CommsManager::publishLiveVitals() {
    AppState& st = AppState::instance();
    JsonDocument doc;
    std::string msg_id;
    populateEnvelopeHeader(doc, "vitals.live", msg_id);

    HistorySampleRecord hist{};
    std::string sess_id;
    {
        StateLock lock(st.mutex());
        if (!st.monitoring) return;
        sess_id = st.session_id;

        JsonObject p = doc["payload"].to<JsonObject>();
        p["session_id"] = st.session_id;

        // HR
        JsonObject hr = p["hr"].to<JsonObject>();
        if (st.ppg.hr_bpm.has_value()) hr["v"] = *st.ppg.hr_bpm;
        else                           hr["v"] = nullptr;
        hr["q"]     = hw2::toString(st.ppg.hr_quality);
        hr["state"] = hw2::toString(st.alerts.hr.state);
        if (st.alerts.hr.z.has_value()) hr["z"] = *st.alerts.hr.z;
        else                            hr["z"] = nullptr;

        // SpO2
        JsonObject sp = p["spo2"].to<JsonObject>();
        if (st.ppg.spo2_pct.has_value()) sp["v"] = *st.ppg.spo2_pct;
        else                             sp["v"] = nullptr;
        sp["q"]          = hw2::toString(st.ppg.spo2_quality);
        sp["state"]      = hw2::toString(st.alerts.spo2.state);
        if (st.alerts.spo2.z.has_value()) sp["z"] = *st.alerts.spo2.z;
        else                              sp["z"] = nullptr;
        sp["calibrated"] = false;

        // Wrist Skin Temp
        JsonObject tp = p["temp"].to<JsonObject>();
        if (st.temp.temp_c.has_value()) tp["v"] = *st.temp.temp_c;
        else                            tp["v"] = nullptr;
        tp["q"]     = hw2::toString(st.temp.quality);
        tp["state"] = hw2::toString(st.alerts.temp.state);
        if (st.alerts.temp.z.has_value()) tp["z"] = *st.alerts.temp.z;
        else                              tp["z"] = nullptr;
        tp["site"]  = "skin";

        // Motion
        JsonObject mo = p["motion"].to<JsonObject>();
        mo["activity"]        = hw2::toString(st.motion.activity);
        mo["enmo_mg"]         = st.motion.enmo_mg;
        mo["gyro_dps"]        = st.motion.gyro_dps;
        mo["gyro_x_dps"]      = st.motion.gyro_x_dps;
        mo["gyro_y_dps"]      = st.motion.gyro_y_dps;
        mo["gyro_z_dps"]      = st.motion.gyro_z_dps;
        mo["pitch"]           = st.motion.pitch_deg;
        mo["roll"]            = st.motion.roll_deg;
        mo["orientation_ref"] = st.motion.orientation_ref;
        mo["impact"]          = st.motion.impact;
        mo["still_s"]         = st.motion.still_s;

        // PPG Optical Diagnostics
        JsonObject ppg = p["ppg"].to<JsonObject>();
        ppg["pi"]     = st.ppg.pi_pct;
        ppg["ir_dc"]  = static_cast<uint32_t>(st.ppg.ir_dc);
        ppg["red_dc"] = static_cast<uint32_t>(st.ppg.red_dc);

        p["overall"] = hw2::toString(st.alerts.overall);

        JsonObject bat = p["battery"].to<JsonObject>();
        bat["pct"]      = st.battery.pct;
        bat["mv"]       = st.battery.mv;
        bat["charging"] = st.battery.charging;
        bat["valid"]    = st.battery.valid;

        p["rssi"]       = st.link.rssi;
        p["acq_lat_ms"] = st.acq_lat_ms;

        // Populate history record simultaneously (PROTOCOL.md §3.1)
        hist.ts_utc   = doc["ts_utc"].as<std::string>();
        hist.hr       = st.ppg.hr_bpm;
        hist.hr_q     = st.ppg.hr_quality;
        hist.spo2     = st.ppg.spo2_pct;
        hist.spo2_q   = st.ppg.spo2_quality;
        hist.temp     = st.temp.temp_c;
        hist.temp_q   = st.temp.quality;
        hist.activity = st.motion.activity;
        hist.enmo_mg  = st.motion.enmo_mg;
        hist.overall  = st.alerts.overall;
    }

    StorageManager::instance().appendHistorySample(sess_id, hist);

    std::string json;
    serializeJson(doc, json);
    const bool ble_was_primary = WiFi.status() != WL_CONNECTED && !g_mqtt_transport.isConnected();
    sendEnvelope("vitals/live", json, false);
    // Mirror live vitals to a connected dashboard over BLE even when the base
    // station is reachable over Wi-Fi. When BLE is the only link, sendEnvelope
    // already published the notification, so avoid sending it twice.
    if (g_ble_transport.isConnected() && !ble_was_primary) {
        g_ble_transport.publishEnvelope("vitals/live", json, false);
    }
}

void CommsManager::flushHistoryBatches() {
    // Split history batches to comfortably fit <= 2048 B MQTT envelope (~8 records per envelope)
    while (StorageManager::instance().pendingHistoryCount() > 0) {
        std::string sess_id;
        auto batch = StorageManager::instance().popPendingHistoryBatch(8, sess_id);
        if (batch.empty()) break;

        JsonDocument doc;
        std::string msg_id;
        populateEnvelopeHeader(doc, "vitals.history", msg_id);
        JsonObject p = doc["payload"].to<JsonObject>();
        p["session_id"] = sess_id;
        JsonArray arr = p["records"].to<JsonArray>();
        for (const auto& r : batch) {
            JsonObject o = arr.add<JsonObject>();
            o["ts_utc"] = r.ts_utc;
            if (r.hr.has_value()) o["hr"] = *r.hr; else o["hr"] = nullptr;
            o["hr_q"] = hw2::toString(r.hr_q);
            if (r.spo2.has_value()) o["spo2"] = *r.spo2; else o["spo2"] = nullptr;
            o["spo2_q"] = hw2::toString(r.spo2_q);
            if (r.temp.has_value()) o["temp"] = *r.temp; else o["temp"] = nullptr;
            o["temp_q"] = hw2::toString(r.temp_q);
            o["activity"] = hw2::toString(r.activity);
            o["enmo_mg"]  = r.enmo_mg;
            o["overall"]  = hw2::toString(r.overall);
        }

        std::string json;
        serializeJson(doc, json);

        hw2::OutboxRecord rec{};
        rec.msg_id        = msg_id;
        rec.topic_suffix  = "vitals/history";
        rec.envelope_json = std::move(json);
        rec.is_sos        = false;
        rec.created_ms    = millis();
        StorageManager::instance().enqueueReliable(std::move(rec), false);
    }
}

void CommsManager::publishDeviceStatus(bool online) {
    AppState& st = AppState::instance();
    JsonDocument doc;
    std::string msg_id;
    populateEnvelopeHeader(doc, "device.status", msg_id);
    JsonObject p = doc["payload"].to<JsonObject>();
    {
        StateLock lock(st.mutex());
        p["online"]     = online;
        p["fw_version"] = HW2_FW_VERSION;
        p["uptime_s"]   = millis() / 1000;
        p["heap_free"]  = ESP.getFreeHeap();
        p["rssi"]       = st.link.rssi;
        p["transport"]  = st.link.mqtt_connected ? "wifi"
                                                 : (st.link.wifi_connected ? "http"
                                                                           : (st.link.ble_connected ? "ble" : "offline"));

        JsonObject bat = p["battery"].to<JsonObject>();
        bat["pct"]      = st.battery.pct;
        bat["mv"]       = st.battery.mv;
        bat["charging"] = st.battery.charging;
        bat["valid"]    = st.battery.valid;

        JsonObject sen = p["sensors"].to<JsonObject>();
        sen["max30102"] = hw2::toString(st.sensors.max30102);
        sen["max30205"] = hw2::toString(st.sensors.max30205);
        sen["mpu6050"]  = hw2::toString(st.sensors.mpu6050);
        sen["ds3231"]   = hw2::toString(st.sensors.ds3231);
        sen["touch"]    = hw2::toString(st.sensors.touch);
        sen["mic"]      = hw2::toString(st.sensors.mic);
        sen["speaker"]  = hw2::toString(st.sensors.speaker);

        p["time_src"]   = hw2::toString(st.timeSource());
        p["monitoring"] = st.monitoring;
        if (st.monitoring && !st.session_id.empty()) {
            p["session_id"] = st.session_id;
        } else {
            p["session_id"] = nullptr;
        }
        p["outbox_depth"]     = StorageManager::instance().outboxDepth();
        p["baseline_version"] = st.baseline.version;
    }

    std::string json;
    serializeJson(doc, json);
    sendEnvelope("device/status", json, true);
}

void CommsManager::enqueueSessionEvent(const std::string& session_id, bool is_start, uint32_t samples) {
    AppState& st = AppState::instance();
    JsonDocument doc;
    std::string msg_id;
    populateEnvelopeHeader(doc, "session.event", msg_id);
    JsonObject p = doc["payload"].to<JsonObject>();
    p["session_id"] = session_id;
    p["action"]     = is_start ? "start" : "stop";
    p["at"]         = doc["ts_utc"].as<std::string>();
    {
        StateLock lock(st.mutex());
        JsonObject ok = p["sensors_ok"].to<JsonObject>();
        ok["max30102"] = (st.sensors.max30102 == hw2::SensorHealth::OK);
        ok["max30205"] = (st.sensors.max30205 == hw2::SensorHealth::OK);
        ok["mpu6050"]  = (st.sensors.mpu6050  == hw2::SensorHealth::OK);
    }
    if (!is_start) {
        p["samples"] = samples;
    }

    std::string json;
    serializeJson(doc, json);

    hw2::OutboxRecord rec{};
    rec.msg_id        = msg_id;
    rec.topic_suffix  = "device/session";
    rec.envelope_json = std::move(json);
    rec.is_sos        = false;
    rec.created_ms    = millis();
    StorageManager::instance().enqueueReliable(std::move(rec), true);
}

void CommsManager::enqueueAlertEvent(const hw2::AlertEvent& ev, const std::string& session_id) {
    JsonDocument doc;
    std::string msg_id;
    populateEnvelopeHeader(doc, "alert.event", msg_id);
    JsonObject p = doc["payload"].to<JsonObject>();
    p["alert_id"]       = ev.alert_id;
    p["kind"]           = hw2::toString(ev.kind);
    p["metric"]         = hw2::toString(ev.metric);
    p["level"]          = hw2::toString(ev.level);
    p["previous_level"] = hw2::toString(ev.previous_level);
    if (ev.value.has_value()) p["value"] = *ev.value; else p["value"] = nullptr;
    if (ev.z.has_value())     p["z"]     = *ev.z;     else p["z"]     = nullptr;

    if (ev.has_baseline) {
        JsonObject b = p["baseline"].to<JsonObject>();
        b["center"]         = ev.baseline_used.center;
        b["scale"]          = ev.baseline_used.scale;
        b["version"]        = ev.baseline_version;
        b["activity_group"] = ev.activity_group;
    } else {
        p["baseline"] = nullptr;
    }
    p["activity"]   = hw2::toString(ev.activity);
    p["quality"]    = hw2::toString(ev.quality);
    p["rule"]       = ev.rule;
    p["reason"]     = ev.reason;
    p["started_at"] = hw2::formatIso8601UtcMs(ev.started_epoch_s * 1000);
    if (!session_id.empty()) p["session_id"] = session_id;
    else                     p["session_id"] = nullptr;

    // Topic selection per PROTOCOL.md §3.1: alerts/warning for RED, alerts/caution for AMBER/resolved
    const bool is_red_topic = (ev.level == hw2::AlertLevel::RED) ||
                              (ev.previous_level == hw2::AlertLevel::RED && ev.kind == hw2::AlertKind::DEESCALATED);
    const char* suffix = is_red_topic ? "alerts/warning" : "alerts/caution";

    std::string json;
    serializeJson(doc, json);

    hw2::OutboxRecord rec{};
    rec.msg_id        = msg_id;
    rec.event_id      = ev.alert_id;
    rec.topic_suffix  = suffix;
    rec.envelope_json = std::move(json);
    rec.is_sos        = false;
    rec.created_ms    = millis();
    StorageManager::instance().enqueueReliable(std::move(rec), true);
}

void CommsManager::enqueueSosEvent(const hw2::SosTransitionOut& tr) {
    if (!tr.emit_sos_event) return;

    AppState& st = AppState::instance();
    JsonDocument doc;
    std::string msg_id;
    populateEnvelopeHeader(doc, "sos.event", msg_id);
    const std::string now_iso = doc["ts_utc"].as<std::string>();
    const std::string trig_iso = hw2::formatIso8601UtcMs(tr.triggered_epoch_s * 1000);

    {
        StateLock lock(st.mutex());
        JsonObject p = doc["payload"].to<JsonObject>();
        p["event_id"]     = tr.event_id;
        p["status"]       = hw2::toString(tr.status);
        p["trigger"]      = hw2::toString(tr.trigger);
        p["triggered_at"] = trig_iso;
        p["attempt"]      = tr.attempt;

        JsonObject lv = p["latest_vitals"].to<JsonObject>();
        if (st.ppg.hr_bpm.has_value()) lv["hr"]["v"] = *st.ppg.hr_bpm; else lv["hr"]["v"] = nullptr;
        lv["hr"]["q"] = hw2::toString(st.ppg.hr_quality);
        if (st.ppg.spo2_pct.has_value()) lv["spo2"]["v"] = *st.ppg.spo2_pct; else lv["spo2"]["v"] = nullptr;
        lv["spo2"]["q"] = hw2::toString(st.ppg.spo2_quality);
        if (st.temp.temp_c.has_value()) lv["temp"]["v"] = *st.temp.temp_c; else lv["temp"]["v"] = nullptr;
        lv["temp"]["q"]    = hw2::toString(st.temp.quality);
        lv["captured_at"]  = now_iso;

        JsonObject mo = p["motion"].to<JsonObject>();
        mo["activity"] = hw2::toString(st.motion.activity);
        mo["impact"]   = st.motion.impact;
        mo["still_s"]  = st.motion.still_s;

        p["battery"]["pct"] = st.battery.pct;
        p["battery"]["valid"] = st.battery.valid;
        p["battery"]["valid"] = st.battery.valid;
        if (st.monitoring && !st.session_id.empty()) p["session_id"] = st.session_id;
        else                                         p["session_id"] = nullptr;
    }

    // Record permanently in device SOS log (never deleted on ACK — PROTOCOL.md §7.5)
    SosLogEntry log_entry{};
    log_entry.event_id      = tr.event_id;
    log_entry.status        = tr.status;
    log_entry.trigger       = tr.trigger;
    log_entry.triggered_utc = trig_iso;
    log_entry.updated_utc   = now_iso;
    StorageManager::instance().appendSosLog(log_entry);

    std::string json;
    serializeJson(doc, json);

    hw2::OutboxRecord rec{};
    rec.msg_id        = msg_id;
    rec.event_id      = tr.event_id;
    rec.topic_suffix  = "emergency/sos";
    rec.envelope_json = std::move(json);
    rec.is_sos        = true;
    rec.created_ms    = millis();
    // Persisted immediately to LittleFS BEFORE first transmission attempt (PROTOCOL.md §7.1)
    StorageManager::instance().enqueueReliable(std::move(rec), true);
}

void CommsManager::enqueueReminderEvent(const hw2::ReminderEventOut& ev) {
    JsonDocument doc;
    std::string msg_id;
    populateEnvelopeHeader(doc, "reminder.event", msg_id);
    JsonObject p = doc["payload"].to<JsonObject>();
    p["event_id"]    = ev.event_id;
    p["reminder_id"] = ev.reminder_id;
    p["action"]      = hw2::toString(ev.action);
    p["at"]          = hw2::formatIso8601UtcMs(ev.at_epoch_s * 1000);
    if (ev.snooze_until_s > 0) {
        p["snooze_until"] = hw2::formatIso8601UtcMs(ev.snooze_until_s * 1000);
    }
    if (ev.include_reminder) {
        JsonObject r = p["reminder"].to<JsonObject>();
        r["reminder_id"]         = ev.reminder.reminder_id;
        r["title"]               = ev.reminder.title;
        r["category"]            = hw2::toString(ev.reminder.category);
        r["due_at"]              = hw2::formatIso8601UtcMs(ev.reminder.due_epoch_s * 1000);
        r["repeat"]              = hw2::toString(ev.reminder.repeat);
        r["repeat_interval_min"] = ev.reminder.repeat_interval_min;
        r["notes"]               = ev.reminder.notes;
        r["created_by"]          = ev.reminder.created_by;
    }

    std::string json;
    serializeJson(doc, json);

    hw2::OutboxRecord rec{};
    rec.msg_id        = msg_id;
    rec.event_id      = ev.event_id;
    rec.topic_suffix  = "reminders/events";
    rec.envelope_json = std::move(json);
    rec.is_sos        = false;
    rec.created_ms    = millis();
    StorageManager::instance().enqueueReliable(std::move(rec), true);
}

void CommsManager::sendAssistantTypedRequest(const std::string& question, bool want_audio) {
    if (question.empty()) return;

    AppState& st = AppState::instance();
    JsonDocument doc;
    std::string msg_id;
    const uint32_t seq = populateEnvelopeHeader(doc, "assistant.request", msg_id);
    std::string req_id;
    {
        StateLock lock(st.mutex());
        req_id                   = st.seq_gen.formatAssistantRequestId(seq);
        st.assistant_pending     = true;
        st.pending_req_id        = req_id;
        st.pending_question      = question;
        st.pending_req_sent_ms   = millis();
    }

    JsonObject p = doc["payload"].to<JsonObject>();
    p["request_id"] = req_id;
    p["text"]       = question;
    p["mode"]       = "typed";
    p["want_audio"] = want_audio;

    // Use the authenticated request/response HTTP endpoint when Wi-Fi is up.
    // MQTT is still used as a fallback, but a connected broker must not hide a
    // failed publish or a missing downlink subscription from the watch UI.
    if (WiFi.status() == WL_CONNECTED) {
        std::string req_payload;
        serializeJson(p, req_payload);
        if (postHttpAssistantSync(req_payload)) return;
        StateLock lock(st.mutex());
        st.pending_req_sent_ms = millis();
    }

    if (g_mqtt_transport.isConnected()) {
        std::string json;
        serializeJson(doc, json);
        if (g_mqtt_transport.publishEnvelope("assistant/requests", json, false)) return;
    }

    if (g_ble_transport.isConnected()) {
        std::string json;
        serializeJson(doc, json);
        if (g_ble_transport.publishEnvelope("assistant/requests", json, false)) return;
    }

    StateLock lock(st.mutex());
    st.assistant_pending = false;
    AssistantTurn turn{};
    turn.request_id = req_id;
    turn.question   = question;
    turn.error      = "Assistant request could not reach the base station.";
    if (st.assistant_history.size() >= 10) st.assistant_history.pop_front();
    st.assistant_history.push_back(std::move(turn));
}

bool CommsManager::postHttpAssistantSync(const std::string& req_payload_json) {
    std::string api_url, dev_id, token;
    {
        AppState& st = AppState::instance();
        StateLock lock(st.mutex());
        api_url = st.prov.api_base_url;
        dev_id  = st.device_id;
        token   = st.prov.device_token;
    }
    if (api_url.empty() || token.empty()) return false;

    HTTPClient http;
    while (!api_url.empty() && api_url.back() == '/') api_url.pop_back();
    const std::string endpoint = api_url + "/api/v1/device/assistant";
    if (!http.begin(endpoint.c_str())) return false;
    // HTTPClient accepts a 16-bit timeout; keep this below 65,535 ms.
    http.setTimeout(65000);
    http.addHeader("Content-Type", "application/json");
    const std::string auth_hdr = "Device " + dev_id + ":" + token;
    http.addHeader("Authorization", auth_hdr.c_str());

    const int code = http.POST(reinterpret_cast<uint8_t*>(const_cast<char*>(req_payload_json.data())),
                               req_payload_json.size());
    if (code >= 200 && code < 300) {
        String resp = http.getString();
        JsonDocument wrap;
        JsonDocument body;
        const auto parse_err = deserializeJson(body, resp);
        const char* response_id = body["request_id"] | "";
        if (parse_err || response_id[0] == '\0') {
            http.end();
            return false;
        }
        wrap["payload"] = body;
        std::string s;
        serializeJson(wrap, s);
        handleDownlink("down/assistant", reinterpret_cast<const uint8_t*>(s.data()), s.size());
        http.end();
        return true;
    }
    http.end();
    return false;
}

void CommsManager::checkAssistantTimeout() {
    AppState& st = AppState::instance();
    StateLock lock(st.mutex());
    if (!st.assistant_pending) return;
    // Backend model inference can take up to OLLAMA_TIMEOUT_S (60 s).
    if (millis() - st.pending_req_sent_ms >= 75000) {
        st.assistant_pending = false;
        AssistantTurn turn{};
        turn.request_id = st.pending_req_id;
        turn.question   = st.pending_question;
        turn.error      = "Request timed out (75 s). Base AI unreachable.";
        if (st.assistant_history.size() >= 10) st.assistant_history.pop_front();
        st.assistant_history.push_back(std::move(turn));
    }
}

void CommsManager::handleAckPayload(const uint8_t* data, size_t len) {
    JsonDocument doc;
    if (deserializeJson(doc, data, len)) return;
    JsonVariant p = doc["payload"].is<JsonObject>()
                        ? doc["payload"].as<JsonVariant>()
                        : doc.as<JsonVariant>();

    std::vector<std::string> msg_ids;
    std::vector<std::string> event_ids;
    std::vector<std::string> dups;

    if (p["msg_ids"].is<JsonArray>()) {
        for (JsonVariant v : p["msg_ids"].as<JsonArray>()) {
            if (v.is<const char*>()) msg_ids.emplace_back(v.as<const char*>());
        }
    }
    if (p["event_ids"].is<JsonArray>()) {
        for (JsonVariant v : p["event_ids"].as<JsonArray>()) {
            if (v.is<const char*>()) {
                std::string eid = v.as<const char*>();
                event_ids.push_back(eid);
                // Mark active SOS as received on server ACK (PROTOCOL.md §5)
                AppState& st = AppState::instance();
                StateLock lock(st.mutex());
                st.sos.onServerAck(eid);
            }
        }
    }
    if (p["duplicates"].is<JsonArray>()) {
        for (JsonVariant v : p["duplicates"].as<JsonArray>()) {
            if (v.is<const char*>()) dups.emplace_back(v.as<const char*>());
        }
    }
    StorageManager::instance().acknowledgeOutbox(msg_ids, event_ids, dups);
    if (!msg_ids.empty() || !event_ids.empty()) {
        AppState& st = AppState::instance();
        StateLock lock(st.mutex());
        st.link.acked_messages += static_cast<uint32_t>(msg_ids.size());
    }

    if (p["messages"].is<JsonArray>()) {
        for (JsonVariant m : p["messages"].as<JsonArray>()) {
            if (!m.is<JsonObject>()) continue;
            JsonDocument wrap;
            wrap["payload"] = m;
            std::string s;
            serializeJson(wrap, s);
            handleDownlink("down/message", reinterpret_cast<const uint8_t*>(s.data()), s.size());
        }
    }
}

void CommsManager::handleDownlink(const char* topic_suffix, const uint8_t* data, size_t len) {
    AppState& st = AppState::instance();
    {
        StateLock lock(st.mutex());
        ++st.link.rx_messages;
        st.link.last_sync_ms = millis();
    }

    if (std::strcmp(topic_suffix, "down/ack") == 0) {
        handleAckPayload(data, len);
        return;
    }

    JsonDocument doc;
    if (deserializeJson(doc, data, len)) return;
    JsonVariant p = doc["payload"].is<JsonObject>()
                        ? doc["payload"].as<JsonVariant>()
                        : doc.as<JsonVariant>();

    if (std::strcmp(topic_suffix, "down/start") == 0) {
        bool monitoring = false;
        {
            StateLock lock(st.mutex());
            monitoring = st.monitoring;
        }
        if (!monitoring) requestStartMonitoring();
        return;
    }

    if (std::strcmp(topic_suffix, "down/config") == 0) {
        {
            StateLock lock(st.mutex());
            if (p["astronaut_id"].isNull()) st.config.astronaut_id.clear();
            else st.config.astronaut_id = p["astronaut_id"] | "";
            st.config.astronaut_name    = p["astronaut_name"] | "Unassigned";
            st.config.tz_offset_min     = p["tz_offset_min"] | st.config.tz_offset_min;
            st.config.live_interval_ms  = p["live_interval_ms"] | 1000;
            st.config.history_batch_s   = p["history_batch_s"] | 60;
            st.config.heartbeat_s       = p["heartbeat_s"] | 30;
            st.config.low_battery_pct   = p["low_battery_pct"] | 20;
            if (p["safety_net"].is<JsonObject>()) {
                JsonObject sn = p["safety_net"];
                st.config.safety_net.hr_red_low      = sn["hr"]["red_low"] | 40.0;
                st.config.safety_net.hr_red_high     = sn["hr"]["red_high"] | 180.0;
                st.config.safety_net.hr_amber_low    = sn["hr"]["amber_low"] | 45.0;
                st.config.safety_net.hr_amber_high   = sn["hr"]["amber_high"] | 150.0;
                st.config.safety_net.spo2_red_low    = sn["spo2"]["red_low"] | 88.0;
                st.config.safety_net.spo2_amber_low  = sn["spo2"]["amber_low"] | 92.0;
                st.config.safety_net.temp_amber_high = sn["temp"]["amber_high"] | 37.5;
                st.config.safety_net.temp_red_high   = sn["temp"]["red_high"] | 39.0;
            }
        }
        StorageManager::instance().markConfigDirty();
    } else if (std::strcmp(topic_suffix, "down/baseline") == 0) {
        auto parseGrp = [](JsonVariant v) -> std::optional<hw2::BaselineGroupStats> {
            if (!v.is<JsonObject>()) return std::nullopt;
            hw2::BaselineGroupStats g{};
            g.center = v["center"] | 0.0;
            g.scale  = v["scale"] | 1.0;
            g.n      = v["n"] | 0;
            return g;
        };
        {
            StateLock lock(st.mutex());
            st.baseline.version    = p["version"] | 0;
            st.baseline.status     = p["status"] | "established";
            st.baseline.confidence = p["confidence"] | 0.0;
            JsonObject m = p["metrics"];
            if (m) {
                st.baseline.hr.rest     = parseGrp(m["hr"]["rest"]);
                st.baseline.hr.light    = parseGrp(m["hr"]["light"]);
                st.baseline.hr.active   = parseGrp(m["hr"]["active"]);
                st.baseline.spo2.rest   = parseGrp(m["spo2"]["rest"]);
                st.baseline.spo2.light  = parseGrp(m["spo2"]["light"]);
                st.baseline.spo2.active = parseGrp(m["spo2"]["active"]);
                st.baseline.temp.rest   = parseGrp(m["temp"]["rest"]);
                st.baseline.temp.light  = parseGrp(m["temp"]["light"]);
                st.baseline.temp.active = parseGrp(m["temp"]["active"]);
                st.has_approved_baseline = (st.baseline.version > 0);
            }
        }
        StorageManager::instance().markBaselineDirty();
    } else if (std::strcmp(topic_suffix, "down/reminders") == 0) {
        const uint32_t srv_ver = p["server_version"] | 0;
        std::vector<hw2::ReminderItem> srv_items;
        if (p["reminders"].is<JsonArray>()) {
            for (JsonObject o : p["reminders"].as<JsonArray>()) {
                hw2::ReminderItem item{};
                item.reminder_id         = o["reminder_id"] | "";
                item.title               = o["title"] | "";
                item.category            = hw2::parseReminderCategory(o["category"] | "custom");
                if (const char* due_s = o["due_at"] | static_cast<const char*>(nullptr)) {
                    item.due_epoch_s = hw2::parseIso8601UtcSeconds(due_s).value_or(0);
                }
                item.status              = hw2::parseReminderStatus(o["status"] | "scheduled");
                item.repeat              = hw2::parseReminderRepeat(o["repeat"] | "none");
                item.repeat_interval_min = o["repeat_interval_min"] | 0;
                if (const char* snz_s = o["snooze_until"] | static_cast<const char*>(nullptr)) {
                    item.snooze_until_s = hw2::parseIso8601UtcSeconds(snz_s).value_or(0);
                }
                item.notes               = o["notes"] | "";
                item.created_by          = "server";
                if (const char* upd_s = o["updated_at"] | static_cast<const char*>(nullptr)) {
                    item.updated_epoch_s = hw2::parseIso8601UtcSeconds(upd_s).value_or(0);
                }
                if (!item.reminder_id.empty()) {
                    srv_items.push_back(std::move(item));
                }
            }
        }
        {
            StateLock lock(st.mutex());
            st.reminders.applySnapshot(srv_ver, srv_items);
        }
        StorageManager::instance().markRemindersDirty();
    } else if (std::strcmp(topic_suffix, "down/time") == 0) {
        if (const char* utc_s = p["utc"] | static_cast<const char*>(nullptr)) {
            if (auto ep = hw2::parseIso8601UtcSeconds(utc_s)) {
                st.setTimeFromServerOrCli(*ep);
                requestSyncRtcEpoch(*ep);
            }
        }
    } else if (std::strcmp(topic_suffix, "down/sos") == 0) {
        const std::string eid  = p["event_id"] | "";
        const hw2::SosStatus s = hw2::parseSosStatus(p["status"] | "");
        const std::string by   = p["by"] | "";
        const std::string note = p["note"] | "";
        const std::string at   = p["at"] | "";
        {
            StateLock lock(st.mutex());
            st.sos.onServerStatus(eid, s, by, note, at);
        }
        StorageManager::instance().updateSosLogStatus(eid, s, by, note, at);
    } else if (std::strcmp(topic_suffix, "down/message") == 0) {
        CrewMessageItem msg{};
        const std::string received_message_id = p["message_id"] | "";
        msg.message_id = received_message_id;
        msg.from       = p["from"] | "Mission Control";
        msg.text       = p["text"] | "";
        msg.at_utc     = p["at"] | "";
        msg.priority   = p["priority"] | "normal";
        msg.read       = false;
        if (msg.text.empty()) return;

        bool duplicate = false;
        {
            StateLock lock(st.mutex());
            if (!msg.message_id.empty()) {
                for (const auto& existing : st.crew_messages) {
                    if (existing.message_id == msg.message_id) {
                        duplicate = true;
                        break;
                    }
                }
            }
            if (!duplicate) {
                st.crew_messages.push_front(std::move(msg));
                while (st.crew_messages.size() > 16) st.crew_messages.pop_back();
                ++st.unread_crew_messages;
            }
        }
        if (!duplicate) {
            UiManager::instance().notifyNewCrewMessage();
            requestPlayTonePattern(4);

            if (!received_message_id.empty()) {
                JsonDocument ack_doc;
                std::string ack_msg_id;
                populateEnvelopeHeader(ack_doc, "crew.message.ack", ack_msg_id);
                JsonObject ack_payload = ack_doc["payload"].to<JsonObject>();
                ack_payload["message_id"] = received_message_id;
                std::string ack_json;
                serializeJson(ack_doc, ack_json);

                hw2::OutboxRecord ack_rec{};
                ack_rec.msg_id = ack_msg_id;
                ack_rec.topic_suffix = "message/ack";
                ack_rec.envelope_json = std::move(ack_json);
                ack_rec.created_ms = millis();
                StorageManager::instance().enqueueReliable(std::move(ack_rec), true);
            }
        }
    } else if (std::strcmp(topic_suffix, "down/assistant") == 0) {
        AssistantTurn turn{};
        turn.request_id = p["request_id"] | "";
        turn.answer     = p["text"] | (p["answer"] | "");
        turn.intent     = p["intent"] | "";
        turn.audio_url  = p["audio_url"] | "";
        turn.error      = p["error"] | "";
        turn.latency_ms = p["latency_ms"] | 0;
        if (p["sources"].is<JsonArray>()) {
            for (JsonObject src : p["sources"].as<JsonArray>()) {
                AssistantCitation c{};
                c.n     = src["n"] | 1;
                c.title = src["title"] | "";
                c.year  = src["year"] | 0;
                turn.sources.push_back(std::move(c));
            }
        }
        {
            StateLock lock(st.mutex());
            turn.question = st.pending_question;
            st.assistant_pending = false;
            if (st.assistant_history.size() >= 10) st.assistant_history.pop_front();
            st.assistant_history.push_back(turn);
        }
        if (!turn.audio_url.empty()) {
            requestReadAloudUrl(turn.audio_url);
        }
    } else if (std::strcmp(topic_suffix, "down/time") == 0) {
        const std::string utc_s = p["utc"] | "";
        if (auto ep = hw2::parseIso8601UtcSeconds(utc_s)) {
            st.setTimeFromServerOrCli(*ep);
            requestSyncRtcEpoch(*ep);
        }
    }
}

}  // namespace hw2_app
