#include "storage_manager.h"

#include <ArduinoJson.h>
#include <LittleFS.h>
#include <Preferences.h>
#include <esp_heap_caps.h>

#include <algorithm>
#include <cstdio>
#include <cstring>

namespace hw2_app {

namespace {
constexpr const char* kNvsNamespace  = "hw2_prov";
constexpr const char* kFileOutbox    = "/outbox.json";
constexpr const char* kFileConfig    = "/config.json";
constexpr const char* kFileBaseline  = "/baseline.json";
constexpr const char* kFileReminders = "/reminders.json";
constexpr const char* kFileSosLog    = "/sos_log.json";
constexpr const char* kFileHistory   = "/history_ring.jsonl";
constexpr size_t kMaxPendingHistory  = 600;  // 10 min RAM ring + LittleFS append log
constexpr size_t kMaxOutboxFileBytes = 40 * 1024;
constexpr size_t kMaxOutboxRecords   = 16;
constexpr size_t kMinHeapForFileIo   = 16 * 1024;
constexpr size_t kMaxOutboxMsgIdBytes = 96;
constexpr size_t kMaxOutboxEventIdBytes = 128;
constexpr size_t kMaxOutboxTopicBytes = 64;
constexpr size_t kMinOutboxCopyBlockBytes = 4096;

bool isValidUtf8Json(const std::string& s) {
    if (s.empty() || s.size() > hw2_cfg::kMqttBufferSize * 2) return false;
    const auto* bytes = reinterpret_cast<const uint8_t*>(s.data());
    const size_t n = s.size();
    size_t i = 0;
    while (i < n) {
        const uint8_t b = bytes[i];
        if (b < 0x80) {
            if (b < 0x20 && b != '\t' && b != '\n' && b != '\r') return false;
            ++i;
        } else if ((b & 0xE0) == 0xC0) {
            if (i + 1 >= n || b < 0xC2 || (bytes[i + 1] & 0xC0) != 0x80) return false;
            i += 2;
        } else if ((b & 0xF0) == 0xE0) {
            if (i + 2 >= n || (bytes[i + 1] & 0xC0) != 0x80 || (bytes[i + 2] & 0xC0) != 0x80) return false;
            if (b == 0xE0 && bytes[i + 1] < 0xA0) return false;
            if (b == 0xED && bytes[i + 1] >= 0xA0) return false;
            i += 3;
        } else if ((b & 0xF8) == 0xF0) {
            if (i + 3 >= n || b > 0xF4 ||
                (bytes[i + 1] & 0xC0) != 0x80 ||
                (bytes[i + 2] & 0xC0) != 0x80 ||
                (bytes[i + 3] & 0xC0) != 0x80) return false;
            if (b == 0xF0 && bytes[i + 1] < 0x90) return false;
            if (b == 0xF4 && bytes[i + 1] >= 0x90) return false;
            i += 4;
        } else {
            return false;
        }
    }
    JsonDocument env_doc;
    if (deserializeJson(env_doc, s)) return false;
    if (!env_doc.is<JsonObject>()) return false;
    return env_doc["v"].is<int>() &&
           env_doc["type"].is<const char*>() &&
           env_doc["msg_id"].is<const char*>() &&
           env_doc["device_id"].is<const char*>() &&
           env_doc["payload"].is<JsonObject>();
}

bool writeJsonString(File& file, const std::string& value) {
    if (file.write(static_cast<uint8_t>('"')) != 1) return false;
    for (const unsigned char c : value) {
        const char* escaped = nullptr;
        switch (c) {
            case '"': escaped = "\\\""; break;
            case '\\': escaped = "\\\\"; break;
            case '\b': escaped = "\\b"; break;
            case '\f': escaped = "\\f"; break;
            case '\n': escaped = "\\n"; break;
            case '\r': escaped = "\\r"; break;
            case '\t': escaped = "\\t"; break;
            default: break;
        }
        if (escaped) {
            if (file.write(reinterpret_cast<const uint8_t*>(escaped), std::strlen(escaped)) !=
                std::strlen(escaped)) return false;
        } else if (c < 0x20) {
            char control[7]{};
            const int length = std::snprintf(control, sizeof(control), "\\u%04x", c);
            if (length != 6 || file.write(reinterpret_cast<const uint8_t*>(control), 6) != 6) return false;
        } else if (file.write(c) != 1) {
            return false;
        }
    }
    return file.write(static_cast<uint8_t>('"')) == 1;
}
}  // namespace

StorageManager& StorageManager::instance() {
    static StorageManager s_inst;
    return s_inst;
}

StorageManager::StorageManager() {
    io_mtx_ = xSemaphoreCreateMutex();
}

bool StorageManager::begin() {
    fs_ready_ = LittleFS.begin(true);
    AppState& st = AppState::instance();
    {
        StateLock lock(st.mutex());
        loadProvisioning(st.prov);
    }
    if (fs_ready_) {
        loadCachedState();
    }
    return fs_ready_;
}

void StorageManager::startTask() {
    if (task_handle_) return;
    xTaskCreatePinnedToCore(taskEntry, "StorageTask", 6144, this,
                            hw2_cfg::kPrioStorageTask, &task_handle_, hw2_cfg::kCoreComms);
}

void StorageManager::taskEntry(void* arg) {
    static_cast<StorageManager*>(arg)->taskLoop();
}

void StorageManager::taskLoop() {
    while (true) {
        ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(2000));
        if (!fs_ready_) continue;

        if (outbox_dirty_) {
            xSemaphoreTake(io_mtx_, portMAX_DELAY);
            outbox_dirty_ = !flushOutboxLocked();
            xSemaphoreGive(io_mtx_);
        }
        if (config_dirty_) {
            config_dirty_ = false;
            saveConfigFile();
        }
        if (baseline_dirty_) {
            baseline_dirty_ = false;
            saveBaselineFile();
        }
        if (reminders_dirty_) {
            reminders_dirty_ = false;
            saveRemindersFile();
        }
        if (sos_log_dirty_) {
            sos_log_dirty_ = false;
            saveSosLogFile();
        }
    }
}

void StorageManager::loadProvisioning(ProvisioningConfig& out) {
    Preferences prefs;
    if (!prefs.begin(kNvsNamespace, true)) {
        return;
    }
    out.wifi_ssid        = prefs.isKey("wifi_ssid") ? prefs.getString("wifi_ssid", "").c_str() : "";
    out.wifi_user        = prefs.isKey("wifi_user") ? prefs.getString("wifi_user", "").c_str() : "";
    out.wifi_pass        = prefs.isKey("wifi_pass") ? prefs.getString("wifi_pass", "").c_str() : "";
    out.mqtt_host        = prefs.getString("mqtt_host", "").c_str();
    out.mqtt_port        = prefs.getUShort("mqtt_port", 1883);
    out.api_base_url     = prefs.getString("api_url", "").c_str();
    out.device_token     = prefs.getString("dev_token", "").c_str();
    out.audio_volume_pct = prefs.getUChar("vol_pct", 70);
    out.auto_monitor     = prefs.getBool("mon_on", true);
    out.touch_calibrated = prefs.getBool("tcal_ok", false);
    if (out.touch_calibrated && prefs.getBytesLength("tcal") == sizeof(uint16_t) * 5) {
        prefs.getBytes("tcal", out.touch_cal_data.data(), sizeof(uint16_t) * 5);
    }
    prefs.end();
}

void StorageManager::saveProvisioning(const ProvisioningConfig& in) {
    Preferences prefs;
    if (!prefs.begin(kNvsNamespace, false)) {
        return;
    }
    prefs.putString("wifi_ssid", in.wifi_ssid.c_str());
    prefs.putString("wifi_user", in.wifi_user.c_str());
    prefs.putString("wifi_pass", in.wifi_pass.c_str());
    prefs.putString("mqtt_host", in.mqtt_host.c_str());
    prefs.putUShort("mqtt_port", in.mqtt_port);
    prefs.putString("api_url", in.api_base_url.c_str());
    prefs.putString("dev_token", in.device_token.c_str());
    prefs.putUChar("vol_pct", in.audio_volume_pct);
    prefs.putBool("mon_on", in.auto_monitor);
    prefs.putBool("tcal_ok", in.touch_calibrated);
    if (in.touch_calibrated) {
        prefs.putBytes("tcal", in.touch_cal_data.data(), sizeof(uint16_t) * 5);
    }
    prefs.end();
}

void StorageManager::loadCachedState() {
    xSemaphoreTake(io_mtx_, portMAX_DELAY);
    loadOutboxLocked();
    xSemaphoreGive(io_mtx_);

    AppState& st = AppState::instance();

    // Load cached runtime config
    if (LittleFS.exists(kFileConfig)) {
        File f = LittleFS.open(kFileConfig, "r");
        if (f) {
            JsonDocument doc;
            if (!deserializeJson(doc, f)) {
                StateLock lock(st.mutex());
                st.config.astronaut_id     = doc["astronaut_id"] | "";
                st.config.astronaut_name   = doc["astronaut_name"] | "Unassigned";
                st.config.tz_offset_min    = doc["tz_offset_min"] | 0;
                st.config.live_interval_ms = doc["live_interval_ms"] | 1000;
                st.config.history_batch_s  = doc["history_batch_s"] | 60;
                st.config.heartbeat_s      = doc["heartbeat_s"] | 30;
                st.config.low_battery_pct  = doc["low_battery_pct"] | 20;
                if (doc["safety_net"].is<JsonObject>()) {
                    JsonObject sn = doc["safety_net"];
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
            f.close();
        }
    }

    // Load cached personal baseline
    if (LittleFS.exists(kFileBaseline)) {
        File f = LittleFS.open(kFileBaseline, "r");
        if (f) {
            JsonDocument doc;
            if (!deserializeJson(doc, f)) {
                auto loadGroup = [](JsonVariant v) -> std::optional<hw2::BaselineGroupStats> {
                    if (!v.is<JsonObject>()) return std::nullopt;
                    hw2::BaselineGroupStats g{};
                    g.center = v["center"] | 0.0;
                    g.scale  = v["scale"] | 1.0;
                    g.n      = v["n"] | 0;
                    return g;
                };
                StateLock lock(st.mutex());
                st.baseline.version    = doc["version"] | 0;
                st.baseline.status     = doc["status"] | "learning";
                st.baseline.confidence = doc["confidence"] | 0.0;
                JsonObject m = doc["metrics"];
                if (m) {
                    st.baseline.hr.rest     = loadGroup(m["hr"]["rest"]);
                    st.baseline.hr.light    = loadGroup(m["hr"]["light"]);
                    st.baseline.hr.active   = loadGroup(m["hr"]["active"]);
                    st.baseline.spo2.rest   = loadGroup(m["spo2"]["rest"]);
                    st.baseline.spo2.light  = loadGroup(m["spo2"]["light"]);
                    st.baseline.spo2.active = loadGroup(m["spo2"]["active"]);
                    st.baseline.temp.rest   = loadGroup(m["temp"]["rest"]);
                    st.baseline.temp.light  = loadGroup(m["temp"]["light"]);
                    st.baseline.temp.active = loadGroup(m["temp"]["active"]);
                    st.has_approved_baseline = (st.baseline.version > 0);
                }
            }
            f.close();
        }
    }

    // Load cached reminders
    if (LittleFS.exists(kFileReminders)) {
        File f = LittleFS.open(kFileReminders, "r");
        if (f) {
            JsonDocument doc;
            if (!deserializeJson(doc, f) && doc["items"].is<JsonArray>()) {
                std::vector<hw2::ReminderItem> loaded;
                for (JsonObject obj : doc["items"].as<JsonArray>()) {
                    hw2::ReminderItem item{};
                    item.reminder_id         = obj["id"] | "";
                    item.title               = obj["title"] | "";
                    item.category            = hw2::parseReminderCategory(obj["cat"] | "custom");
                    item.due_epoch_s         = obj["due"] | 0LL;
                    item.status              = hw2::parseReminderStatus(obj["st"] | "scheduled");
                    item.repeat              = hw2::parseReminderRepeat(obj["rep"] | "none");
                    item.repeat_interval_min = obj["iv"] | 0;
                    item.snooze_until_s      = obj["snz"] | 0LL;
                    item.notes               = obj["notes"] | "";
                    item.created_by          = obj["by"] | "device";
                    item.updated_epoch_s     = obj["upd"] | 0LL;
                    if (!item.reminder_id.empty()) {
                        loaded.push_back(std::move(item));
                    }
                }
                StateLock lock(st.mutex());
                st.reminders.setItems(std::move(loaded));
            }
            f.close();
        }
    }

    // Load permanent SOS incident log
    if (LittleFS.exists(kFileSosLog)) {
        File f = LittleFS.open(kFileSosLog, "r");
        if (f) {
            JsonDocument doc;
            if (!deserializeJson(doc, f) && doc["entries"].is<JsonArray>()) {
                StateLock lock(st.mutex());
                st.sos_log.clear();
                for (JsonObject obj : doc["entries"].as<JsonArray>()) {
                    SosLogEntry e{};
                    e.event_id      = obj["event_id"] | "";
                    e.status        = hw2::parseSosStatus(obj["status"] | "active");
                    e.triggered_utc = obj["triggered_utc"] | "";
                    e.operator_by   = obj["by"] | "";
                    e.operator_note = obj["note"] | "";
                    e.updated_utc   = obj["updated_utc"] | "";
                    st.sos_log.push_back(std::move(e));
                }
            }
            f.close();
        }
    }

    {
        StateLock lock(st.mutex());
        st.link.outbox_depth = outboxDepth();
    }
}

void StorageManager::loadOutboxLocked() {
    if (!fs_ready_ || !LittleFS.exists(kFileOutbox)) return;
    File f = LittleFS.open(kFileOutbox, "r");
    if (!f) return;

    // A backlog from a long Wi-Fi outage can exceed ESP32 RAM when parsed as
    // one JSON document. Keep only a bounded queue; the API deduplicates already
    // delivered message IDs and the watch reports fresh measurements afterward.
    if (f.size() > kMaxOutboxFileBytes) {
        f.close();
        outbox_.clear();
        LittleFS.remove(kFileOutbox);
        Serial.println("[STORAGE] Oversized stale outbox cleared; preventing reboot loop.");
        return;
    }

    JsonDocument doc;
    bool dropped_corrupt = false;
    const DeserializationError parse_error = deserializeJson(doc, f);
    if (!parse_error && doc["records"].is<JsonArray>()) {
        std::vector<hw2::OutboxRecord> recs;
        recs.reserve(kMaxOutboxRecords);
        for (JsonObject o : doc["records"].as<JsonArray>()) {
            const char* msg_id       = o["m"] | "";
            const char* event_id     = o["e"] | "";
            const char* topic_suffix = o["t"] | "";
            const char* envelope     = o["p"] | "";
            if (strnlen(msg_id, kMaxOutboxMsgIdBytes + 1) > kMaxOutboxMsgIdBytes ||
                strnlen(event_id, kMaxOutboxEventIdBytes + 1) > kMaxOutboxEventIdBytes ||
                strnlen(topic_suffix, kMaxOutboxTopicBytes + 1) > kMaxOutboxTopicBytes ||
                strnlen(envelope, hw2_cfg::kMqttBufferSize + 1) > hw2_cfg::kMqttBufferSize) {
                dropped_corrupt = true;
                continue;
            }

            hw2::OutboxRecord r{};
            r.msg_id        = msg_id;
            r.event_id      = event_id;
            r.topic_suffix  = topic_suffix;
            r.envelope_json = envelope;
            r.is_sos        = o["s"] | false;
            r.created_ms    = 0;
            r.last_sent_ms  = 0;  // Ready immediately on reboot
            r.attempts      = 0;
            if (r.msg_id.empty() || r.envelope_json.empty() || r.envelope_json.size() > 2048 ||
                !isValidUtf8Json(r.envelope_json)) {
                dropped_corrupt = true;
                continue;
            }
            if (recs.size() < kMaxOutboxRecords) {
                recs.push_back(std::move(r));
            } else {
                dropped_corrupt = true;
                // Preserve SOS records ahead of older non-emergency entries.
                const auto victim = std::find_if(recs.begin(), recs.end(),
                                                 [](const auto& item) { return !item.is_sos; });
                if (r.is_sos && victim != recs.end()) {
                    recs.erase(victim);
                    recs.push_back(std::move(r));
                }
            }
        }
        outbox_.setRecords(std::move(recs));
    } else {
        dropped_corrupt = true;
        outbox_.clear();
    }
    f.close();
    if (dropped_corrupt) {
        outbox_dirty_ = !flushOutboxLocked();
    }
}

bool StorageManager::flushOutboxLocked() {
    if (!fs_ready_ || ESP.getFreeHeap() < kMinHeapForFileIo) return false;
    File f = LittleFS.open(kFileOutbox, "w");
    if (!f) return false;

    auto writeRaw = [&f](const char* value) {
        const size_t length = std::strlen(value);
        return f.write(reinterpret_cast<const uint8_t*>(value), length) == length;
    };
    bool first = true;
    if (!writeRaw("{\"records\":[")) {
        f.close();
        return false;
    }
    for (const auto& r : outbox_.records()) {
        if ((!first && !writeRaw(",")) || !writeRaw("{\"m\":" ) ||
            !writeJsonString(f, r.msg_id) || !writeRaw(",\"e\":" ) ||
            !writeJsonString(f, r.event_id) || !writeRaw(",\"t\":" ) ||
            !writeJsonString(f, r.topic_suffix) || !writeRaw(",\"p\":" ) ||
            !writeJsonString(f, r.envelope_json) || !writeRaw(",\"s\":" ) ||
            !writeRaw(r.is_sos ? "true" : "false") || !writeRaw("}")) {
            f.close();
            return false;
        }
        first = false;
    }
    const bool saved = writeRaw("]}");
    f.close();
    return saved;
}

void StorageManager::saveConfigFile() {
    if (!fs_ready_) return;
    AppState& st = AppState::instance();
    JsonDocument doc;
    {
        StateLock lock(st.mutex());
        doc["astronaut_id"]     = st.config.astronaut_id;
        doc["astronaut_name"]   = st.config.astronaut_name;
        doc["tz_offset_min"]    = st.config.tz_offset_min;
        doc["live_interval_ms"] = st.config.live_interval_ms;
        doc["history_batch_s"]  = st.config.history_batch_s;
        doc["heartbeat_s"]      = st.config.heartbeat_s;
        doc["low_battery_pct"]  = st.config.low_battery_pct;
        JsonObject sn = doc["safety_net"].to<JsonObject>();
        sn["hr"]["red_low"]      = st.config.safety_net.hr_red_low;
        sn["hr"]["red_high"]     = st.config.safety_net.hr_red_high;
        sn["hr"]["amber_low"]    = st.config.safety_net.hr_amber_low;
        sn["hr"]["amber_high"]   = st.config.safety_net.hr_amber_high;
        sn["spo2"]["red_low"]    = st.config.safety_net.spo2_red_low;
        sn["spo2"]["amber_low"]  = st.config.safety_net.spo2_amber_low;
        sn["temp"]["amber_high"] = st.config.safety_net.temp_amber_high;
        sn["temp"]["red_high"]   = st.config.safety_net.temp_red_high;
    }
    File f = LittleFS.open(kFileConfig, "w");
    if (f) {
        serializeJson(doc, f);
        f.close();
    }
}

void StorageManager::saveBaselineFile() {
    if (!fs_ready_) return;
    AppState& st = AppState::instance();
    JsonDocument doc;
    {
        StateLock lock(st.mutex());
        doc["version"]    = st.baseline.version;
        doc["status"]     = st.baseline.status;
        doc["confidence"] = st.baseline.confidence;
        JsonObject m = doc["metrics"].to<JsonObject>();
        auto writeGroup = [](JsonObject parent, const char* key, const std::optional<hw2::BaselineGroupStats>& g) {
            if (!g.has_value()) {
                parent[key] = nullptr;
                return;
            }
            JsonObject o = parent[key].to<JsonObject>();
            o["center"] = g->center;
            o["scale"]  = g->scale;
            o["n"]      = g->n;
        };
        JsonObject hr = m["hr"].to<JsonObject>();
        writeGroup(hr, "rest", st.baseline.hr.rest);
        writeGroup(hr, "light", st.baseline.hr.light);
        writeGroup(hr, "active", st.baseline.hr.active);
        JsonObject sp = m["spo2"].to<JsonObject>();
        writeGroup(sp, "rest", st.baseline.spo2.rest);
        JsonObject tp = m["temp"].to<JsonObject>();
        writeGroup(tp, "rest", st.baseline.temp.rest);
    }
    File f = LittleFS.open(kFileBaseline, "w");
    if (f) {
        serializeJson(doc, f);
        f.close();
    }
}

void StorageManager::saveRemindersFile() {
    if (!fs_ready_) return;
    AppState& st = AppState::instance();
    JsonDocument doc;
    {
        StateLock lock(st.mutex());
        JsonArray arr = doc["items"].to<JsonArray>();
        for (const auto& item : st.reminders.items()) {
            JsonObject o = arr.add<JsonObject>();
            o["id"]    = item.reminder_id;
            o["title"] = item.title;
            o["cat"]   = hw2::toString(item.category);
            o["due"]   = item.due_epoch_s;
            o["st"]    = hw2::toString(item.status);
            o["rep"]   = hw2::toString(item.repeat);
            o["iv"]    = item.repeat_interval_min;
            o["snz"]   = item.snooze_until_s;
            o["notes"] = item.notes;
            o["by"]    = item.created_by;
            o["upd"]   = item.updated_epoch_s;
        }
    }
    File f = LittleFS.open(kFileReminders, "w");
    if (f) {
        serializeJson(doc, f);
        f.close();
    }
}

void StorageManager::saveSosLogFile() {
    if (!fs_ready_) return;
    AppState& st = AppState::instance();
    JsonDocument doc;
    {
        StateLock lock(st.mutex());
        JsonArray arr = doc["entries"].to<JsonArray>();
        for (const auto& e : st.sos_log) {
            JsonObject o = arr.add<JsonObject>();
            o["event_id"]      = e.event_id;
            o["status"]        = hw2::toString(e.status);
            o["triggered_utc"] = e.triggered_utc;
            o["by"]            = e.operator_by;
            o["note"]          = e.operator_note;
            o["updated_utc"]   = e.updated_utc;
        }
    }
    File f = LittleFS.open(kFileSosLog, "w");
    if (f) {
        serializeJson(doc, f);
        f.close();
    }
}

void StorageManager::markConfigDirty() {
    config_dirty_ = true;
    if (task_handle_) xTaskNotifyGive(task_handle_);
}

void StorageManager::markBaselineDirty() {
    baseline_dirty_ = true;
    if (task_handle_) xTaskNotifyGive(task_handle_);
}

void StorageManager::markRemindersDirty() {
    reminders_dirty_ = true;
    if (task_handle_) xTaskNotifyGive(task_handle_);
}

void StorageManager::appendSosLog(const SosLogEntry& entry) {
    AppState& st = AppState::instance();
    {
        StateLock lock(st.mutex());
        for (auto& existing : st.sos_log) {
            if (existing.event_id == entry.event_id) {
                existing.status = entry.status;
                existing.updated_utc = entry.updated_utc;
                sos_log_dirty_ = true;
                if (task_handle_) xTaskNotifyGive(task_handle_);
                return;
            }
        }
        if (st.sos_log.size() >= 24) {
            st.sos_log.erase(st.sos_log.begin());
        }
        st.sos_log.push_back(entry);
    }
    sos_log_dirty_ = true;
    if (task_handle_) xTaskNotifyGive(task_handle_);
}

void StorageManager::updateSosLogStatus(const std::string& event_id,
                                        hw2::SosStatus status,
                                        const std::string& by,
                                        const std::string& note,
                                        const std::string& at_utc) {
    AppState& st = AppState::instance();
    {
        StateLock lock(st.mutex());
        for (auto& e : st.sos_log) {
            if (e.event_id == event_id) {
                e.status        = status;
                e.operator_by   = by;
                e.operator_note = note;
                e.updated_utc   = at_utc;
                break;
            }
        }
    }
    sos_log_dirty_ = true;
    if (task_handle_) xTaskNotifyGive(task_handle_);
}

void StorageManager::enqueueReliable(hw2::OutboxRecord rec, bool flush_immediately) {
    size_t depth = 0;
    xSemaphoreTake(io_mtx_, portMAX_DELAY);
    outbox_.enqueue(std::move(rec));
    depth = outbox_.size();
    if (flush_immediately && fs_ready_) {
        outbox_dirty_ = !flushOutboxLocked();
    } else {
        outbox_dirty_ = true;
    }
    xSemaphoreGive(io_mtx_);

    {
        AppState& st = AppState::instance();
        StateLock lock(st.mutex());
        st.link.outbox_depth = depth;
    }
    if (outbox_dirty_ && task_handle_) {
        xTaskNotifyGive(task_handle_);
    }
}

size_t StorageManager::acknowledgeOutbox(const std::vector<std::string>& msg_ids,
                                         const std::vector<std::string>& event_ids,
                                         const std::vector<std::string>& duplicates) {
    size_t removed = 0;
    size_t depth   = 0;
    xSemaphoreTake(io_mtx_, portMAX_DELAY);
    removed = outbox_.acknowledge(msg_ids, event_ids, duplicates);
    depth   = outbox_.size();
    if (removed > 0) {
        outbox_dirty_ = true;
    }
    xSemaphoreGive(io_mtx_);

    if (removed > 0) {
        AppState& st = AppState::instance();
        StateLock lock(st.mutex());
        st.link.outbox_depth   = depth;
        st.link.acked_messages += static_cast<uint32_t>(removed);
        if (task_handle_) xTaskNotifyGive(task_handle_);
    }
    return removed;
}

bool StorageManager::peekNextReadyOutbox(uint64_t now_ms, hw2::OutboxRecord& out_rec) {
    bool found = false;
    bool discarded = false;
    size_t depth = 0;
    xSemaphoreTake(io_mtx_, portMAX_DELAY);
    if (hw2::OutboxRecord* r = outbox_.nextReady(now_ms)) {
        const bool record_size_ok =
            r->msg_id.size() <= kMaxOutboxMsgIdBytes &&
            r->event_id.size() <= kMaxOutboxEventIdBytes &&
            r->topic_suffix.size() <= kMaxOutboxTopicBytes &&
            r->envelope_json.size() <= hw2_cfg::kMqttBufferSize;
        const size_t largest_free = heap_caps_get_largest_free_block(MALLOC_CAP_8BIT);
        if (record_size_ok && largest_free >= kMinOutboxCopyBlockBytes) {
            out_rec = *r;
            found = true;
        } else if (!record_size_ok) {
            Serial.println("[STORAGE] Invalid outbox record skipped; repairing persisted queue.");
            outbox_.discard(r);
            outbox_dirty_ = true;
            depth = outbox_.size();
            discarded = true;
        }
    }
    xSemaphoreGive(io_mtx_);
    if (discarded) {
        AppState& st = AppState::instance();
        StateLock lock(st.mutex());
        st.link.outbox_depth = depth;
    }
    if (outbox_dirty_ && task_handle_) xTaskNotifyGive(task_handle_);
    return found;
}

void StorageManager::markOutboxSent(const std::string& msg_id, uint64_t now_ms) {
    xSemaphoreTake(io_mtx_, portMAX_DELAY);
    outbox_.markSent(msg_id, now_ms);
    xSemaphoreGive(io_mtx_);
}

bool StorageManager::dropOutboxRecord(const std::string& msg_id) {
    if (msg_id.empty()) return false;
    const std::vector<std::string> ids{msg_id};
    const std::vector<std::string> empty;
    return acknowledgeOutbox(ids, empty, empty) > 0;
}

size_t StorageManager::outboxDepth() const {
    xSemaphoreTake(io_mtx_, portMAX_DELAY);
    const size_t n = outbox_.size();
    xSemaphoreGive(io_mtx_);
    return n;
}

std::vector<hw2::OutboxRecord> StorageManager::snapshotOutbox() const {
    xSemaphoreTake(io_mtx_, portMAX_DELAY);
    auto copy = outbox_.records();
    xSemaphoreGive(io_mtx_);
    return copy;
}

void StorageManager::appendHistorySample(const std::string& session_id, const HistorySampleRecord& rec) {
    xSemaphoreTake(io_mtx_, portMAX_DELAY);
    if (history_session_id_ != session_id) {
        history_session_id_ = session_id;
    }
    if (pending_history_.size() >= kMaxPendingHistory) {
        pending_history_.pop_front();
    }
    pending_history_.push_back(rec);

    // Also append rolling compact line to LittleFS ring (bounded at 256 KB)
    if (fs_ready_) {
        File f = LittleFS.open(kFileHistory, "a");
        if (f) {
            if (f.size() > 262144) {
                f.close();
                LittleFS.remove(kFileHistory);
                f = LittleFS.open(kFileHistory, "w");
            }
            if (f) {
                f.printf("%s,%.1f,%s,%.1f,%s,%.2f,%s,%s\n",
                         rec.ts_utc.c_str(),
                         rec.hr.value_or(-1.0f), hw2::toString(rec.hr_q),
                         rec.spo2.value_or(-1.0f), hw2::toString(rec.spo2_q),
                         rec.temp.value_or(-1.0f), hw2::toString(rec.temp_q),
                         hw2::toString(rec.overall));
                f.close();
            }
        }
    }
    xSemaphoreGive(io_mtx_);
}

std::vector<HistorySampleRecord> StorageManager::popPendingHistoryBatch(size_t max_records,
                                                                        std::string& out_session_id) {
    std::vector<HistorySampleRecord> batch;
    xSemaphoreTake(io_mtx_, portMAX_DELAY);
    out_session_id = history_session_id_;
    const size_t n = std::min(max_records, pending_history_.size());
    batch.reserve(n);
    for (size_t i = 0; i < n; ++i) {
        batch.push_back(std::move(pending_history_.front()));
        pending_history_.pop_front();
    }
    xSemaphoreGive(io_mtx_);
    return batch;
}

size_t StorageManager::pendingHistoryCount() const {
    xSemaphoreTake(io_mtx_, portMAX_DELAY);
    const size_t n = pending_history_.size();
    xSemaphoreGive(io_mtx_);
    return n;
}

}  // namespace hw2_app
