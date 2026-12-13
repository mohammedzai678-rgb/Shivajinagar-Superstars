#include "serial_console.h"

#include <LittleFS.h>
#include <WiFi.h>
#include <cstdlib>
#include <cstring>

#include "app_state.h"
#include "storage_manager.h"
#include "ui_manager.h"

namespace hw2_app {

SerialConsole& SerialConsole::instance() {
    static SerialConsole s_inst;
    return s_inst;
}

void SerialConsole::begin() {
    rx_line_.reserve(160);
    Serial.println();
    Serial.println("============================================================");
    Serial.printf(" HW-2 Astronaut Vitals Wearable (Research Prototype) v%s\n", HW2_FW_VERSION);
    Serial.printf(" Device ID: %s\n", AppState::instance().device_id.c_str());
    Serial.println(" Type 'help' for provisioning & hardware diagnostic CLI.");
    Serial.println("============================================================");
}

void SerialConsole::poll() {
    while (Serial.available() > 0) {
        const int c = Serial.read();
        if (c < 0) break;
        if (c == '\r' || c == '\n') {
            if (!rx_line_.empty()) {
                dispatchCommand(rx_line_);
                rx_line_.clear();
            }
        } else if (c == 0x08 || c == 0x7F) {
            if (!rx_line_.empty()) rx_line_.pop_back();
        } else if (c >= 0x20 && c <= 0x7E && rx_line_.size() < 240) {
            rx_line_.push_back(static_cast<char>(c));
        }
    }
}

std::vector<std::string> SerialConsole::tokenizeQuoted(const std::string& line) {
    std::vector<std::string> tokens;
    std::string cur;
    bool in_quotes = false;
    char quote_ch  = '"';

    for (size_t i = 0; i < line.size(); ++i) {
        const char ch = line[i];
        if (in_quotes) {
            if (ch == quote_ch) {
                in_quotes = false;
            } else if (ch == '\\' && i + 1 < line.size()) {
                cur.push_back(line[++i]);
            } else {
                cur.push_back(ch);
            }
        } else {
            if (ch == '"' || ch == '\'') {
                in_quotes = true;
                quote_ch  = ch;
            } else if (ch == ' ' || ch == '\t') {
                if (!cur.empty()) {
                    tokens.push_back(std::move(cur));
                    cur.clear();
                }
            } else {
                cur.push_back(ch);
            }
        }
    }
    if (!cur.empty()) {
        tokens.push_back(std::move(cur));
    }
    return tokens;
}

void SerialConsole::dispatchCommand(const std::string& line) {
    const auto args = tokenizeQuoted(line);
    if (args.empty()) return;

    const std::string& cmd = args[0];
    if (cmd == "help" || cmd == "?") {
        cmdHelp();
    } else if (cmd == "prov") {
        cmdProv(args);
    } else if (cmd == "diag") {
        cmdDiag(args);
    } else if (cmd == "status") {
        cmdStatus();
    } else if (cmd == "stats") {
        cmdStats();
    } else if (cmd == "time") {
        cmdTime(args);
    } else if (cmd == "outbox") {
        cmdOutbox();
    } else if (cmd == "start") {
        requestStartMonitoring();
        Serial.println("[OK] Monitoring session start requested.");
    } else if (cmd == "soundtest") {
        requestPlayTonePattern(4);
        Serial.println("[OK] Short speaker test tone requested on GPIO27.");
    } else if (cmd == "stop") {
        requestStopMonitoring();
        Serial.println("[OK] Monitoring session stop requested.");
    } else if (cmd == "reboot" || cmd == "reset") {
        Serial.println("[SYS] Rebooting ESP32...");
        Serial.flush();
        delay(100);
        ESP.restart();
    } else {
        Serial.printf("[ERR] Unknown command '%s'. Type 'help'.\n", cmd.c_str());
    }
}

void SerialConsole::cmdHelp() {
    Serial.println("\n--- HW-2 Serial Provisioning & Diagnostics CLI ---");
    Serial.println("  help                          Show this command reference");
    Serial.println("  prov wifi <ssid> [password]   Save WPA2-Personal Wi-Fi credentials to NVS");
    Serial.println("  prov eap <ssid> <user> <pass> Save WPA2-Enterprise (802.1X PEAP) Wi-Fi to NVS");
    Serial.println("  prov mqtt <host> [port]       Save MQTT broker host/port (default 1883) to NVS");
    Serial.println("  prov api <http://host:8000>   Save Backend REST API base URL to NVS");
    Serial.println("  prov token <device_token>     Save opaque device auth token to NVS");
    Serial.println("  diag i2c                      Scan both I2C buses (32/33 and 25/26)");
    Serial.println("  diag tft                      Read TFT controller ID & display parameters");
    Serial.println("  diag touch                    Toggle raw touch controller diagnostics");
    Serial.println("  diag sensors                  Inspect PART_ID/WHO_AM_I, OSF, ADC, DSP & errors");
    Serial.println("  status                        Show device identity, session, time, link & NVS");
    Serial.println("  stats                         Show heap, LittleFS, latency (ms) & link counters");
    Serial.println("  time set <ISO8601Z | epoch>   Set UTC clock & program DS3231 RTC (clears OSF)");
    Serial.println("  outbox                        Inspect persistent LittleFS outbox queue");
    Serial.println("  start | stop                  Start or stop physiological monitoring session");
    Serial.println("  soundtest                     Play a short reminder tone on the speaker output");
    Serial.println("  reboot                        Restart wearable firmware");
}

void SerialConsole::cmdProv(const std::vector<std::string>& args) {
    if (args.size() < 2) {
        Serial.println("[ERR] Usage: prov <wifi|mqtt|api|token> ...");
        return;
    }
    const std::string& sub = args[1];
    AppState& st = AppState::instance();
    ProvisioningConfig copy;

    if (sub == "wifi") {
        if (args.size() < 3) {
            Serial.println("[ERR] Usage: prov wifi <ssid> [password]");
            return;
        }
        {
            StateLock lock(st.mutex());
            if (args[2] == "clear" && args.size() == 3) {
                st.prov.wifi_ssid.clear();
                st.prov.wifi_user.clear();
                st.prov.wifi_pass.clear();
            } else {
                st.prov.wifi_ssid = args[2];
                st.prov.wifi_user.clear();
                st.prov.wifi_pass = (args.size() >= 4) ? args[3] : "";
            }
            copy = st.prov;
        }
        StorageManager::instance().saveProvisioning(copy);
        WiFi.disconnect();
        Serial.printf("[OK] Wi-Fi SSID '%s' saved to NVS (reconnecting).\n", copy.wifi_ssid.c_str());
    } else if (sub == "eap") {
        if (args.size() < 5) {
            Serial.println("[ERR] Usage: prov eap <ssid> <username> <password>");
            return;
        }
        {
            StateLock lock(st.mutex());
            st.prov.wifi_ssid = args[2];
            st.prov.wifi_user = args[3];
            st.prov.wifi_pass = args[4];
            copy = st.prov;
        }
        StorageManager::instance().saveProvisioning(copy);
        WiFi.disconnect();
        Serial.printf("[OK] WPA2-Enterprise Wi-Fi '%s' (user='%s') saved to NVS.\n",
                      args[2].c_str(), args[3].c_str());
    } else if (sub == "mqtt") {
        if (args.size() < 3) {
            Serial.println("[ERR] Usage: prov mqtt <host> [port]");
            return;
        }
        uint16_t port = 1883;
        if (args.size() >= 4) {
            const int p = std::atoi(args[3].c_str());
            if (p > 0 && p <= 65535) port = static_cast<uint16_t>(p);
        }
        {
            StateLock lock(st.mutex());
            st.prov.mqtt_host = args[2];
            st.prov.mqtt_port = port;
            copy = st.prov;
        }
        StorageManager::instance().saveProvisioning(copy);
        Serial.printf("[OK] MQTT broker '%s:%u' saved to NVS.\n", args[2].c_str(), port);
    } else if (sub == "api") {
        if (args.size() < 3) {
            Serial.println("[ERR] Usage: prov api <http://host:port>");
            return;
        }
        std::string url = args[2];
        while (!url.empty() && url.back() == '/') url.pop_back();
        {
            StateLock lock(st.mutex());
            st.prov.api_base_url = url;
            copy = st.prov;
        }
        StorageManager::instance().saveProvisioning(copy);
        Serial.printf("[OK] API base URL '%s' saved to NVS.\n", url.c_str());
    } else if (sub == "token") {
        if (args.size() < 3) {
            Serial.println("[ERR] Usage: prov token <device_token>");
            return;
        }
        {
            StateLock lock(st.mutex());
            st.prov.device_token = args[2];
            copy = st.prov;
        }
        StorageManager::instance().saveProvisioning(copy);
        Serial.printf("[OK] Device token (%u chars) saved to NVS [MASKED].\n",
                      static_cast<unsigned>(args[2].size()));
    } else {
        Serial.printf("[ERR] Unknown prov target '%s'. Expected wifi|mqtt|api|token.\n", sub.c_str());
    }
}

void SerialConsole::cmdDiag(const std::vector<std::string>& args) {
    if (args.size() < 2) {
        Serial.println("[ERR] Usage: diag <i2c|tft|touch|sensors>");
        return;
    }
    const std::string& sub = args[1];
    if (sub == "i2c") {
        printI2cBusScan(Serial);
    } else if (sub == "tft") {
        // Request UITask (sole SPI owner) to perform RDID4/RDDID readback safely
        UiManager::instance().requestTftDiag();
        vTaskDelay(pdMS_TO_TICKS(90));

        uint32_t id = 0;
        bool cal_ok = false;
        std::array<uint16_t, 5> cal{};
        {
            AppState& st = AppState::instance();
            StateLock lock(st.mutex());
            id     = st.tft_diag_id;
            cal_ok = st.prov.touch_calibrated;
            cal    = st.prov.touch_cal_data;
        }
        const char* drv =
#if defined(ST7789_DRIVER)
            "ST7789";
#elif defined(ILI9488_DRIVER)
            "ILI9488";
#else
            "ILI9341";
#endif
        Serial.println("\n--- TFT & Touch SPI Diagnostics (Item H2) ---");
        Serial.printf("  Compiled Driver : %s (%ux%u landscape)\n",
                      drv, hw2_cfg::kScreenWidth, hw2_cfg::kScreenHeight);
        Serial.printf("  SPI Pins        : SCK=%d MOSI=%d MISO=%d CS=%d DC=%d RST=%d\n",
                      hw2_cfg::kPinSpiSck, hw2_cfg::kPinSpiMosi, hw2_cfg::kPinSpiMiso,
                      hw2_cfg::kPinTftCs, hw2_cfg::kPinTftDc, hw2_cfg::kPinTftRst);
        Serial.printf("  Touch Pins      : T_CS=%d T_IRQ=%d (IRQ pin level=%d)\n",
                      hw2_cfg::kPinTouchCs, hw2_cfg::kPinTouchIrq,
                      digitalRead(hw2_cfg::kPinTouchIrq));
        Serial.printf("  Read ID Reg     : 0x%08X (ILI9341 typically reports 0x009341xx)\n", id);
        Serial.printf("  Touch Calib     : %s [%u, %u, %u, %u, %u]\n",
                      cal_ok ? "NVS_CALIBRATED" : "DEFAULT",
                      cal[0], cal[1], cal[2], cal[3], cal[4]);
    } else if (sub == "touch") {
        UiManager::instance().requestTouchDiagnostics();
        Serial.println("[OK] Raw touch diagnostics toggled; press and hold the panel to check Z/XY values.");
    } else if (sub == "sensors") {
        printSensorHardwareDiag(Serial);
    } else {
        Serial.printf("[ERR] Unknown diag target '%s'. Expected i2c|tft|touch|sensors.\n", sub.c_str());
    }
}

void SerialConsole::cmdStatus() {
    AppState& st = AppState::instance();
    const std::string utc_now = st.nowIso8601Utc();
    const hw2::TimeSource tsrc = st.timeSource();

    StateLock lock(st.mutex());
    Serial.println("\n--- HW-2 Wearable Status ---");
    Serial.printf("  Device ID       : %s (Boot: %s, FW: v%s)\n",
                  st.device_id.c_str(), st.boot_id.c_str(), HW2_FW_VERSION);
    Serial.printf("  Astronaut       : %s (%s)\n",
                  st.config.astronaut_id.empty() ? "null" : st.config.astronaut_id.c_str(),
                  st.config.astronaut_name.c_str());
    Serial.printf("  UTC Time        : %s (source=%s, tz_offset=%d min)\n",
                  utc_now.c_str(), hw2::toString(tsrc), st.config.tz_offset_min);
    Serial.printf("  Monitoring      : %s (session=%s, samples=%u)\n",
                  st.monitoring ? "ACTIVE" : "STOPPED",
                  st.session_id.empty() ? "none" : st.session_id.c_str(),
                  st.session_samples);
    Serial.printf("  Overall Alert   : %s (Baseline v%u %s)\n",
                  hw2::toString(st.alerts.overall),
                  st.baseline.version, st.baseline.status.c_str());
    Serial.printf("  SOS State       : %s (%s)\n",
                  hw2::toString(st.sos.status()),
                  st.sos.eventId().empty() ? "none" : st.sos.eventId().c_str());
    Serial.printf("  NVS Wi-Fi SSID  : %s (pass=%s)\n",
                  st.prov.wifi_ssid.empty() ? "[UNSET]" : st.prov.wifi_ssid.c_str(),
                  st.prov.wifi_pass.empty() ? "[EMPTY]" : "[SET]");
    Serial.printf("  NVS MQTT Broker : %s:%u\n",
                  st.prov.mqtt_host.empty() ? "[UNSET]" : st.prov.mqtt_host.c_str(),
                  st.prov.mqtt_port);
    Serial.printf("  NVS API URL     : %s (token=%s)\n",
                  st.prov.api_base_url.empty() ? "[UNSET]" : st.prov.api_base_url.c_str(),
                  st.prov.device_token.empty() ? "[EMPTY]" : "[SET]");
    Serial.printf("  Network Link    : WiFi=%s (%d dBm) BLE=%s MQTT=%s HTTP_Fallback=%s\n",
                  st.link.wifi_connected ? "UP" : "DOWN",
                  static_cast<int>(st.link.rssi),
                  st.link.ble_connected ? "UP" : "DOWN",
                  st.link.mqtt_connected ? "UP" : "DOWN",
                  st.link.http_fallback_mode ? "YES" : "NO");
}

void SerialConsole::cmdStats() {
    AppState& st = AppState::instance();
    const size_t fs_total = LittleFS.totalBytes();
    const size_t fs_used  = LittleFS.usedBytes();
    const size_t ob_depth = StorageManager::instance().outboxDepth();
    const size_t hist_cnt = StorageManager::instance().pendingHistoryCount();

    StateLock lock(st.mutex());
    Serial.println("\n--- Runtime Performance & Resource Telemetry ---");
    Serial.printf("  Uptime          : %lu s\n", static_cast<unsigned long>(millis() / 1000));
    Serial.printf("  Heap SRAM       : free=%u B, min_free=%u B\n",
                  ESP.getFreeHeap(), ESP.getMinFreeHeap());
    Serial.printf("  LittleFS Flash  : used=%u KB / total=%u KB\n",
                  static_cast<unsigned>(fs_used / 1024),
                  static_cast<unsigned>(fs_total / 1024));
    Serial.printf("  DSP Acq Latency : %u ms (1 Hz sensor + AlertEngine tick)\n", st.acq_lat_ms);
    Serial.printf("  Sensor->TFT Lat : %u ms\n", st.sensor_to_display_lat_ms);
    Serial.printf("  I2C Recoveries  : BusA=%u, BusB=%u\n", st.i2c_a_recoveries, st.i2c_b_recoveries);
    Serial.printf("  Link Counters   : TX=%u, RX=%u, ACK=%u, MQTT_Reconn=%u\n",
                  st.link.tx_messages, st.link.rx_messages,
                  st.link.acked_messages, st.link.mqtt_reconnects);
    Serial.printf("  Queues          : Outbox=%u, PendingHistory=%u\n",
                  static_cast<unsigned>(ob_depth), static_cast<unsigned>(hist_cnt));
}

void SerialConsole::cmdTime(const std::vector<std::string>& args) {
    if (args.size() < 3 || args[1] != "set") {
        Serial.println("[ERR] Usage: time set <YYYY-MM-DDTHH:MM:SSZ | unix_epoch_s>");
        return;
    }
    const std::string& val = args[2];
    std::optional<int64_t> epoch_s = hw2::parseIso8601UtcSeconds(val);
    if (!epoch_s.has_value()) {
        char* endp = nullptr;
        const long long raw = std::strtoll(val.c_str(), &endp, 10);
        if (endp && *endp == '\0' && raw > 946684800LL) {
            epoch_s = static_cast<int64_t>(raw);
        }
    }

    if (!epoch_s.has_value()) {
        Serial.printf("[ERR] Invalid UTC timestamp '%s'. Expected ISO-8601Z or epoch > 946684800.\n",
                      val.c_str());
        return;
    }

    AppState::instance().setTimeFromServerOrCli(*epoch_s);
    const bool rtc_queued = requestSyncRtcEpoch(*epoch_s);
    Serial.printf("[OK] System UTC set to %s (DS3231 sync %s).\n",
                  AppState::instance().nowIso8601Utc().c_str(),
                  rtc_queued ? "queued" : "skipped");
}

void SerialConsole::cmdOutbox() {
    const auto recs = StorageManager::instance().snapshotOutbox();
    Serial.printf("\n--- Persistent Outbox (%u records) ---\n", static_cast<unsigned>(recs.size()));
    for (size_t i = 0; i < recs.size(); ++i) {
        const auto& r = recs[i];
        Serial.printf("  [%2u] %s | topic=%s | msg_id=%s | attempts=%u | %u B\n",
                      static_cast<unsigned>(i),
                      r.is_sos ? "SOS " : "NORM",
                      r.topic_suffix.c_str(),
                      r.msg_id.c_str(),
                      r.attempts,
                      static_cast<unsigned>(r.envelope_json.size()));
    }
}

}  // namespace hw2_app
