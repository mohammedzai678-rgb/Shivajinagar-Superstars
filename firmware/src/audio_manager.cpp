#include "audio_manager.h"

#include <ArduinoJson.h>
#include <HTTPClient.h>
#include <WiFi.h>
#include <WiFiClient.h>
#include <esp_timer.h>

#if (HW2_MIC_TYPE == I2S_INMP441) || (HW2_MIC_TYPE == I2S_SPH0645)
#include <driver/i2s.h>
#include <soc/i2s_reg.h>
#else
#include <driver/adc.h>
#endif

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstring>

#include "app_state.h"

namespace hw2_app {

namespace {

struct ParsedHttpUrl {
    std::string host;
    uint16_t port = 80;
    std::string base_path;
    bool valid = false;
};

ParsedHttpUrl parseHttpBaseUrl(const std::string& url) {
    ParsedHttpUrl out{};
    std::string s = url;
    if (s.rfind("http://", 0) == 0) {
        s = s.substr(7);
    } else if (s.rfind("https://", 0) == 0) {
        // ESP32 local LAN base uses plain HTTP; fallback port 80/443 parse
        s = s.substr(8);
        out.port = 443;
    } else if (s.empty()) {
        return out;
    }

    // Trim trailing slash
    while (!s.empty() && s.back() == '/') {
        s.pop_back();
    }

    const size_t slash_pos = s.find('/');
    std::string host_port = (slash_pos == std::string::npos) ? s : s.substr(0, slash_pos);
    if (slash_pos != std::string::npos) {
        out.base_path = s.substr(slash_pos);
    }

    const size_t colon_pos = host_port.find(':');
    if (colon_pos != std::string::npos) {
        out.host = host_port.substr(0, colon_pos);
        const int p = std::atoi(host_port.substr(colon_pos + 1).c_str());
        if (p > 0 && p <= 65535) {
            out.port = static_cast<uint16_t>(p);
        }
    } else {
        out.host = host_port;
    }

    out.valid = !out.host.empty();
    return out;
}

uint16_t readLe16(const uint8_t* p) {
    return static_cast<uint16_t>(p[0]) | (static_cast<uint16_t>(p[1]) << 8);
}

uint32_t readLe32(const uint8_t* p) {
    return static_cast<uint32_t>(p[0]) |
           (static_cast<uint32_t>(p[1]) << 8) |
           (static_cast<uint32_t>(p[2]) << 16) |
           (static_cast<uint32_t>(p[3]) << 24);
}

bool readExactStream(WiFiClient& stream, uint8_t* dst, size_t n, uint32_t timeout_ms = 4000) {
    size_t got = 0;
    const uint32_t t0 = millis();
    while (got < n) {
        if (stream.available() > 0) {
            const int r = stream.read(dst + got, n - got);
            if (r > 0) {
                got += static_cast<size_t>(r);
                continue;
            }
        }
        if (!stream.connected() && stream.available() == 0) {
            return false;
        }
        if (millis() - t0 > timeout_ms) {
            return false;
        }
        vTaskDelay(pdMS_TO_TICKS(2));
    }
    return true;
}

std::string readHttpLine(WiFiClient& client, uint32_t timeout_ms) {
    std::string line;
    const uint32_t t0 = millis();
    while (millis() - t0 < timeout_ms) {
        while (client.available() > 0) {
            const int c = client.read();
            if (c < 0) break;
            if (c == '\n') {
                if (!line.empty() && line.back() == '\r') line.pop_back();
                return line;
            }
            if (line.size() < 512) {
                line.push_back(static_cast<char>(c));
            }
        }
        if (!client.connected() && client.available() == 0) break;
        vTaskDelay(pdMS_TO_TICKS(2));
    }
    if (!line.empty() && line.back() == '\r') line.pop_back();
    return line;
}

void setAppAudioFlags(bool rec, bool play, const char* msg) {
    AppState& st = AppState::instance();
    StateLock lock(st.mutex());
    st.audio_recording = rec;
    st.audio_playing   = play;
    if (msg) {
        st.audio_status_msg = msg;
    }
}

}  // namespace

AudioManager& AudioManager::instance() {
    static AudioManager s_inst;
    return s_inst;
}

uint8_t AudioManager::scaleSampleU8(uint8_t raw_u8, uint8_t volume_pct) {
    const uint8_t capped_pct = std::min<uint8_t>(volume_pct, static_cast<uint8_t>(HW2_AUDIO_MAX_VOLUME));
    const int32_t centered   = static_cast<int32_t>(raw_u8) - 128;
    const int32_t scaled     = (centered * static_cast<int32_t>(capped_pct)) / 100;
    const int32_t out        = std::max<int32_t>(0, std::min<int32_t>(255, scaled + 128));
    return static_cast<uint8_t>(out);
}

bool AudioManager::begin() {
    if (initialized_) return true;

    cmd_q_ = xQueueCreate(12, sizeof(AudioCmd));
    if (!cmd_q_) return false;

    // GPIO27 carries speech PWM and direct audible-frequency piezo alert tones.
    ledcSetup(hw2_cfg::kAudioLedcChannel, hw2_cfg::kAudioPwmFreq, hw2_cfg::kAudioPwmBits);
    ledcAttachPin(hw2_cfg::kPinAudioPwmOut, hw2_cfg::kAudioLedcChannel);
    ledcWrite(hw2_cfg::kAudioLedcChannel, 0);  // Quiet 0% switching when idle

    esp_timer_create_args_t timer_args{};
    timer_args.callback        = &AudioManager::playbackTimerCb;
    timer_args.arg             = this;
    timer_args.dispatch_method = ESP_TIMER_TASK;
    timer_args.name            = "hw2_audio_16k";

    esp_timer_handle_t handle = nullptr;
    if (esp_timer_create(&timer_args, &handle) != ESP_OK) {
        AppState& st = AppState::instance();
        StateLock lock(st.mutex());
        st.sensors.speaker = hw2::SensorHealth::ERROR;
        return false;
    }
    play_timer_  = reinterpret_cast<void*>(handle);
    initialized_ = true;

    {
        AppState& st = AppState::instance();
        StateLock lock(st.mutex());
        cached_vol_pct_.store(st.prov.audio_volume_pct);
        st.sensors.speaker = hw2::SensorHealth::OK;
        st.sensors.mic     = hw2::SensorHealth::OK;
    }
    return true;
}

void AudioManager::startTask() {
    if (!initialized_ && !begin()) return;
    if (task_handle_) return;
    xTaskCreatePinnedToCore(taskEntry, "AudioTask", 8192, this,
                            hw2_cfg::kPrioAudioTask, &task_handle_, hw2_cfg::kCoreComms);
}

void AudioManager::startPushToTalk() {
    if (!cmd_q_) return;
    abort_playback_.store(true);
    ptt_hold_active_.store(true);
    AudioCmd cmd{};
    cmd.type = CmdType::PTT_START;
    xQueueSend(cmd_q_, &cmd, 0);
}

void AudioManager::stopPushToTalk() {
    ptt_hold_active_.store(false);
    if (!cmd_q_) return;
    AudioCmd cmd{};
    cmd.type = CmdType::PTT_STOP;
    xQueueSend(cmd_q_, &cmd, 0);
}

void AudioManager::enqueuePlayUrl(const std::string& audio_url) {
    if (!cmd_q_ || audio_url.empty()) return;
    AudioCmd cmd{};
    cmd.type = CmdType::PLAY_URL;
    std::snprintf(cmd.url, sizeof(cmd.url), "%s", audio_url.c_str());
    xQueueSend(cmd_q_, &cmd, 0);
}

void AudioManager::enqueueTonePattern(uint8_t pattern_id) {
    if (!cmd_q_ || pattern_id == 0) return;
    // Do not interrupt active Push-to-Talk microphone capture unless SOS
    if (recording_.load() && pattern_id != static_cast<uint8_t>(TonePattern::SOS)) {
        return;
    }
    AudioCmd cmd{};
    cmd.type    = CmdType::PLAY_TONE;
    cmd.tone_id = pattern_id;
    xQueueSend(cmd_q_, &cmd, 0);
}

void AudioManager::stopPlayback() {
    abort_playback_.store(true);
    if (!cmd_q_) return;
    AudioCmd cmd{};
    cmd.type = CmdType::STOP_PLAYBACK;
    xQueueSend(cmd_q_, &cmd, 0);
}

void AudioManager::playbackTimerCb(void* arg) {
    static_cast<AudioManager*>(arg)->onPlaybackTick();
}

void AudioManager::onPlaybackTick() {
    const size_t tail = ring_tail_;
    const size_t head = ring_head_;
    if (tail == head) {
        // Hold mid-rail DC bias (128) across short network jitter to avoid speaker clicks
        ledcWrite(hw2_cfg::kAudioLedcChannel, 128);
        return;
    }
    const uint8_t sample = ring_buf_[tail];
    ring_tail_ = (tail + 1) & (kRingSize - 1);
    ledcWrite(hw2_cfg::kAudioLedcChannel, sample);
}

size_t AudioManager::ringAvailableRead() const {
    const size_t head = ring_head_;
    const size_t tail = ring_tail_;
    return (head - tail) & (kRingSize - 1);
}

size_t AudioManager::ringAvailableWrite() const {
    return (kRingSize - 1) - ringAvailableRead();
}

size_t AudioManager::ringWrite(const uint8_t* data, size_t len) {
    const size_t space = ringAvailableWrite();
    const size_t n     = std::min(len, space);
    size_t head        = ring_head_;
    for (size_t i = 0; i < n; ++i) {
        ring_buf_[head] = data[i];
        head = (head + 1) & (kRingSize - 1);
    }
    ring_head_ = head;
    return n;
}

void AudioManager::ringClear() {
    ring_tail_ = 0;
    ring_head_ = 0;
}

void AudioManager::rampPwmLevel(uint8_t from_duty, uint8_t to_duty) {
    if (from_duty == to_duty) return;
    const int step = (to_duty > from_duty) ? 4 : -4;
    int cur = static_cast<int>(from_duty);
    while ((step > 0 && cur < static_cast<int>(to_duty)) ||
           (step < 0 && cur > static_cast<int>(to_duty))) {
        ledcWrite(hw2_cfg::kAudioLedcChannel, static_cast<uint32_t>(cur));
        delayMicroseconds(200);
        cur += step;
    }
    ledcWrite(hw2_cfg::kAudioLedcChannel, to_duty);
}

void AudioManager::taskEntry(void* arg) {
    static_cast<AudioManager*>(arg)->taskLoop();
}

void AudioManager::taskLoop() {
    AudioCmd cmd{};
    while (true) {
        if (xQueueReceive(cmd_q_, &cmd, pdMS_TO_TICKS(250)) != pdTRUE) {
            continue;
        }

        {
            AppState& st = AppState::instance();
            StateLock lock(st.mutex());
            cached_vol_pct_.store(st.prov.audio_volume_pct);
        }

        switch (cmd.type) {
            case CmdType::PTT_START:
                if (ptt_hold_active_.load()) {
                    executePushToTalkSession();
                }
                break;
            case CmdType::PTT_STOP:
                ptt_hold_active_.store(false);
                break;
            case CmdType::PLAY_URL:
                abort_playback_.store(false);
                executePlayUrl(std::string(cmd.url));
                break;
            case CmdType::PLAY_TONE:
                abort_playback_.store(false);
                executeTonePattern(cmd.tone_id);
                break;
            case CmdType::STOP_PLAYBACK:
                ringClear();
                break;
        }
    }
}

void AudioManager::pushToneSegment(float freq_hz, uint32_t duration_ms, uint8_t volume_pct) {
    const uint32_t total_samples = (hw2_cfg::kAudioSampleRateHz * duration_ms) / 1000;
    constexpr float kTwoPi = 6.283185307f;
    const float phase_inc = (freq_hz > 1.0f)
                                ? (kTwoPi * freq_hz / static_cast<float>(hw2_cfg::kAudioSampleRateHz))
                                : 0.0f;
    float phase = 0.0f;
    uint8_t chunk[256];
    uint32_t generated = 0;

    while (generated < total_samples && !abort_playback_.load()) {
        const size_t n = std::min<size_t>(sizeof(chunk), total_samples - generated);
        for (size_t i = 0; i < n; ++i) {
            if (freq_hz <= 1.0f) {
                chunk[i] = 128;
            } else {
                // Soft envelope attack/decay (64 samples) prevents clicks between notes
                const uint32_t idx = generated + static_cast<uint32_t>(i);
                float env = 1.0f;
                if (idx < 64) env = static_cast<float>(idx) / 64.0f;
                else if (total_samples - idx < 64) env = static_cast<float>(total_samples - idx) / 64.0f;

                const float s = std::sin(phase) * env;
                phase += phase_inc;
                if (phase >= kTwoPi) phase -= kTwoPi;
                const int raw_u8 = std::max(0, std::min(255, static_cast<int>(128.0f + s * 105.0f)));
                chunk[i] = scaleSampleU8(static_cast<uint8_t>(raw_u8), volume_pct);
            }
        }

        size_t written = 0;
        while (written < n && !abort_playback_.load()) {
            written += ringWrite(chunk + written, n - written);
            if (written < n) vTaskDelay(pdMS_TO_TICKS(4));
        }
        generated += static_cast<uint32_t>(n);
    }
}

void AudioManager::executeTonePattern(uint8_t pattern_id) {
    if (!play_timer_) return;
    const uint8_t vol = cached_vol_pct_.load();
    const bool critical_tone = (pattern_id == static_cast<uint8_t>(TonePattern::SOS) ||
                                pattern_id == static_cast<uint8_t>(TonePattern::RED) ||
                                pattern_id == static_cast<uint8_t>(TonePattern::REMINDER));
    if (vol == 0 && !critical_tone) {
        return;  // Critical alerts, reminders, and crew messages remain audible when media volume is muted.
    }
    ringClear();
    playing_.store(true);
    auto* timer = reinterpret_cast<esp_timer_handle_t>(play_timer_);
    esp_timer_stop(timer);

    // Drive the directly connected passive piezo on GPIO27 at its audible tone
    // frequency. The normal speech path uses a 312.5 kHz PWM carrier for an
    // external amplifier, which is too quiet for a piezo connected straight to GPIO.
    auto piezo_tone = [this](uint32_t frequency_hz, uint32_t duration_ms) {
        if (abort_playback_.load()) return;
        ledcWrite(hw2_cfg::kAudioLedcChannel, 0);
        ledcSetup(hw2_cfg::kAudioLedcChannel, frequency_hz, hw2_cfg::kAudioPwmBits);
        ledcWrite(hw2_cfg::kAudioLedcChannel, 128);  // 50% duty, full 3.3 V GPIO swing
        vTaskDelay(pdMS_TO_TICKS(duration_ms));
        ledcWrite(hw2_cfg::kAudioLedcChannel, 0);
    };
    auto piezo_gap = [this](uint32_t duration_ms) {
        ledcWrite(hw2_cfg::kAudioLedcChannel, 0);
        if (duration_ms > 0) vTaskDelay(pdMS_TO_TICKS(duration_ms));
    };

    constexpr uint32_t kPiezoResonantHz = 2400;
    switch (static_cast<TonePattern>(pattern_id)) {
        case TonePattern::AMBER:
            piezo_tone(kPiezoResonantHz, 100);
            piezo_gap(80);
            piezo_tone(kPiezoResonantHz, 130);
            break;
        case TonePattern::RED:
            for (int i = 0; i < 4 && !abort_playback_.load(); ++i) {
                piezo_tone(kPiezoResonantHz, 110);
                if (i < 3) piezo_gap(70);
            }
            break;
        case TonePattern::SOS:
            for (int i = 0; i < 5 && !abort_playback_.load(); ++i) {
                piezo_tone(kPiezoResonantHz, 160);
                if (i < 4) piezo_gap(100);
            }
            break;
        case TonePattern::REMINDER:
            for (int i = 0; i < 3 && !abort_playback_.load(); ++i) {
                piezo_tone(kPiezoResonantHz, 180);
                if (i < 2) piezo_gap(120);
            }
            break;
        default:
            break;
    }

    // Restore the high-frequency audio carrier used for voice playback.
    ledcWrite(hw2_cfg::kAudioLedcChannel, 0);
    ledcSetup(hw2_cfg::kAudioLedcChannel, hw2_cfg::kAudioPwmFreq, hw2_cfg::kAudioPwmBits);
    ledcWrite(hw2_cfg::kAudioLedcChannel, 0);
    ringClear();
    playing_.store(false);
}

void AudioManager::executePlayUrl(const std::string& raw_url) {
    if (!play_timer_ || raw_url.empty()) return;
    if (WiFi.status() != WL_CONNECTED) {
        setAppAudioFlags(false, false, "Offline (no Wi-Fi)");
        return;
    }

    std::string api_base, dev_id, token;
    uint8_t vol_pct = 70;
    {
        AppState& st = AppState::instance();
        StateLock lock(st.mutex());
        api_base = st.prov.api_base_url;
        dev_id   = st.device_id;
        token    = st.prov.device_token;
        vol_pct  = st.prov.audio_volume_pct;
    }

    std::string full_url = raw_url;
    if (full_url[0] == '/') {
        if (api_base.empty()) {
            setAppAudioFlags(false, false, "API URL unset");
            return;
        }
        while (!api_base.empty() && api_base.back() == '/') api_base.pop_back();
        full_url = api_base + full_url;
    }
    if (full_url.find("fmt=") == std::string::npos) {
        full_url += (full_url.find('?') == std::string::npos) ? "?fmt=u8_16k" : "&fmt=u8_16k";
    }

    setAppAudioFlags(false, true, "Fetching audio...");
    playing_.store(true);

    HTTPClient http;
    if (!http.begin(full_url.c_str())) {
        playing_.store(false);
        setAppAudioFlags(false, false, "Audio URL invalid");
        return;
    }
    http.setTimeout(10000);
    if (!dev_id.empty() && !token.empty()) {
        const std::string auth_hdr = "Device " + dev_id + ":" + token;
        http.addHeader("Authorization", auth_hdr.c_str());
    }

    const int code = http.GET();
    if (code != 200) {
        http.end();
        playing_.store(false);
        setAppAudioFlags(false, false, "Audio HTTP err");
        return;
    }

    WiFiClient* stream = http.getStreamPtr();
    uint8_t riff_hdr[12]{};
    if (!stream || !readExactStream(*stream, riff_hdr, 12) ||
        std::memcmp(riff_hdr, "RIFF", 4) != 0 ||
        std::memcmp(riff_hdr + 8, "WAVE", 4) != 0) {
        http.end();
        playing_.store(false);
        setAppAudioFlags(false, false, "Bad WAV header");
        return;
    }

    uint16_t num_channels    = 1;
    uint16_t bits_per_sample = 8;
    uint32_t data_bytes_left = 0;
    bool found_data          = false;

    // Parse RIFF chunks until "data"
    for (int chunk_idx = 0; chunk_idx < 8 && !abort_playback_.load(); ++chunk_idx) {
        uint8_t chdr[8]{};
        if (!readExactStream(*stream, chdr, 8)) break;
        const uint32_t csize = readLe32(chdr + 4);

        if (std::memcmp(chdr, "fmt ", 4) == 0 && csize >= 16) {
            uint8_t fmt_buf[16]{};
            if (!readExactStream(*stream, fmt_buf, 16)) break;
            num_channels    = std::max<uint16_t>(1, readLe16(fmt_buf + 2));
            bits_per_sample = readLe16(fmt_buf + 14);
            uint32_t extra  = csize - 16;
            uint8_t skip[32];
            while (extra > 0) {
                const size_t step = std::min<size_t>(sizeof(skip), extra);
                if (!readExactStream(*stream, skip, step)) break;
                extra -= static_cast<uint32_t>(step);
            }
        } else if (std::memcmp(chdr, "data", 4) == 0) {
            data_bytes_left = csize;
            found_data      = true;
            break;
        } else {
            // Skip metadata chunk (plus odd-byte RIFF pad)
            uint32_t skip_left = csize + (csize & 1U);
            uint8_t skip[64];
            while (skip_left > 0) {
                const size_t step = std::min<size_t>(sizeof(skip), skip_left);
                if (!readExactStream(*stream, skip, step)) break;
                skip_left -= static_cast<uint32_t>(step);
            }
        }
    }

    if (!found_data || data_bytes_left == 0) {
        http.end();
        playing_.store(false);
        setAppAudioFlags(false, false, "Empty WAV");
        return;
    }

    setAppAudioFlags(false, true, "Speaking...");
    ringClear();
    rampPwmLevel(0, 128);
    auto* timer = reinterpret_cast<esp_timer_handle_t>(play_timer_);
    bool timer_started = false;

    uint8_t net_buf[512];
    uint8_t out_buf[512];
    uint32_t last_rx_ms = millis();

    while (data_bytes_left > 0 && !abort_playback_.load()) {
        const int avail = stream->available();
        if (avail > 0) {
            const size_t frame_align = (bits_per_sample == 16 ? 2U : 1U) * num_channels;
            size_t want = std::min<size_t>({sizeof(net_buf), static_cast<size_t>(avail), data_bytes_left});
            if (want >= frame_align) {
                want -= (want % frame_align);
            }
            const int got = stream->read(net_buf, want);
            if (got > 0) {
                last_rx_ms = millis();
                data_bytes_left -= static_cast<uint32_t>(got);

                size_t out_n = 0;
                if (bits_per_sample == 16) {
                    const size_t step = 2U * num_channels;
                    for (size_t i = 0; i + 1 < static_cast<size_t>(got); i += step) {
                        const int16_t s16 = static_cast<int16_t>(readLe16(net_buf + i));
                        const uint8_t u8  = static_cast<uint8_t>((static_cast<int32_t>(s16) >> 8) + 128);
                        out_buf[out_n++]  = scaleSampleU8(u8, vol_pct);
                    }
                } else {
                    const size_t step = num_channels;
                    for (size_t i = 0; i < static_cast<size_t>(got); i += step) {
                        out_buf[out_n++] = scaleSampleU8(net_buf[i], vol_pct);
                    }
                }

                size_t pushed = 0;
                while (pushed < out_n && !abort_playback_.load()) {
                    pushed += ringWrite(out_buf + pushed, out_n - pushed);
                    if (!timer_started && ringAvailableRead() >= 2048) {
                        esp_timer_start_periodic(timer, 62);
                        timer_started = true;
                    }
                    if (pushed < out_n) {
                        vTaskDelay(pdMS_TO_TICKS(3));
                    }
                }
            }
        } else {
            if (!stream->connected() && stream->available() == 0) break;
            if (millis() - last_rx_ms > 5000) break;
            vTaskDelay(pdMS_TO_TICKS(3));
        }
    }

    if (!timer_started && ringAvailableRead() > 0 && !abort_playback_.load()) {
        esp_timer_start_periodic(timer, 62);
        timer_started = true;
    }

    // Drain remaining buffered speech
    const uint32_t drain_t0 = millis();
    while (timer_started && !abort_playback_.load() &&
           ringAvailableRead() > 0 && (millis() - drain_t0 < 2000)) {
        vTaskDelay(pdMS_TO_TICKS(10));
    }

    if (timer_started) {
        esp_timer_stop(timer);
    }
    http.end();
    ringClear();
    rampPwmLevel(128, 0);
    playing_.store(false);
    setAppAudioFlags(false, false, "Ready");
}

bool AudioManager::initMicHardware() {
    if (mic_hw_active_) return true;
    dc_prev_x_ = 0.0f;
    dc_prev_y_ = 0.0f;

#if (HW2_MIC_TYPE == I2S_INMP441) || (HW2_MIC_TYPE == I2S_SPH0645)
    i2s_config_t cfg{};
    cfg.mode                 = static_cast<i2s_mode_t>(I2S_MODE_MASTER | I2S_MODE_RX);
    cfg.sample_rate          = hw2_cfg::kAudioSampleRateHz;
    cfg.bits_per_sample      = I2S_BITS_PER_SAMPLE_32BIT;
    cfg.channel_format       = I2S_CHANNEL_FMT_ONLY_LEFT;
#if HW2_MIC_TYPE == I2S_SPH0645
    cfg.communication_format = I2S_COMM_FORMAT_STAND_MSB;
#else
    cfg.communication_format = I2S_COMM_FORMAT_STAND_I2S;
#endif
    cfg.intr_alloc_flags     = ESP_INTR_FLAG_LEVEL1;
    cfg.dma_buf_count        = 4;
    cfg.dma_buf_len          = 256;
    cfg.use_apll             = false;
    cfg.tx_desc_auto_clear   = false;
    cfg.fixed_mclk           = 0;

    if (i2s_driver_install(I2S_NUM_0, &cfg, 0, nullptr) != ESP_OK) {
        AppState& st = AppState::instance();
        StateLock lock(st.mutex());
        st.sensors.mic = hw2::SensorHealth::ERROR;
        return false;
    }

#if HW2_MIC_TYPE == I2S_SPH0645
    // SPH0645LM4H falling-edge data delay register fix on ESP32 I2S0
    REG_SET_BIT(I2S_TIMING_REG(I2S_NUM_0), BIT(9));
    REG_SET_BIT(I2S_CONF_REG(I2S_NUM_0), I2S_RX_MSB_SHIFT);
#endif

    i2s_pin_config_t pins{};
    pins.mck_io_num   = I2S_PIN_NO_CHANGE;
    pins.bck_io_num   = hw2_cfg::kPinI2sMicBclk;
    pins.ws_io_num    = hw2_cfg::kPinI2sMicWs;
    pins.data_out_num = I2S_PIN_NO_CHANGE;
    pins.data_in_num  = hw2_cfg::kPinI2sMicSd;

    if (i2s_set_pin(I2S_NUM_0, &pins) != ESP_OK) {
        i2s_driver_uninstall(I2S_NUM_0);
        AppState& st = AppState::instance();
        StateLock lock(st.mutex());
        st.sensors.mic = hw2::SensorHealth::ERROR;
        return false;
    }
    i2s_zero_dma_buffer(I2S_NUM_0);
#else
    // Analog electret microphone preamp (MAX9814 / MAX4466) on GPIO36 (ADC1_CH0)
    adc1_config_width(ADC_WIDTH_BIT_12);
    adc1_config_channel_atten(ADC1_CHANNEL_0, ADC_ATTEN_DB_11);
#endif

    mic_hw_active_ = true;
    return true;
}

void AudioManager::deinitMicHardware() {
    if (!mic_hw_active_) return;
#if (HW2_MIC_TYPE == I2S_INMP441) || (HW2_MIC_TYPE == I2S_SPH0645)
    i2s_driver_uninstall(I2S_NUM_0);
#endif
    mic_hw_active_ = false;
}

size_t AudioManager::readMicFrame16k(int16_t* out_pcm, size_t num_samples) {
    if (!mic_hw_active_ || !out_pcm || num_samples == 0) return 0;

#if (HW2_MIC_TYPE == I2S_INMP441) || (HW2_MIC_TYPE == I2S_SPH0645)
    int32_t raw32[256];
    size_t produced = 0;
    while (produced < num_samples) {
        const size_t chunk = std::min<size_t>(256, num_samples - produced);
        size_t bytes_read  = 0;
        if (i2s_read(I2S_NUM_0, raw32, chunk * sizeof(int32_t),
                     &bytes_read, pdMS_TO_TICKS(100)) != ESP_OK) {
            break;
        }
        const size_t got = bytes_read / sizeof(int32_t);
        if (got == 0) break;
        for (size_t i = 0; i < got; ++i) {
            // 24-bit left-aligned I2S slot -> shift >> 14 with DC blocker
            const float x = static_cast<float>(raw32[i] >> 14);
            const float y = x - dc_prev_x_ + 0.995f * dc_prev_y_;
            dc_prev_x_ = x;
            dc_prev_y_ = y;
            const int32_t clamped = std::max<int32_t>(-32768, std::min<int32_t>(32767, static_cast<int32_t>(y)));
            out_pcm[produced++] = static_cast<int16_t>(clamped);
        }
    }
    return produced;
#else
    // Timed 16,000 Hz ADC1_CH0 (GPIO36) burst read (62/63 us alternating = 62.5 us exact)
    int64_t next_us = esp_timer_get_time();
    for (size_t i = 0; i < num_samples; ++i) {
        const int raw12 = adc1_get_raw(ADC1_CHANNEL_0);
        const float x   = static_cast<float>(raw12 - 2048) * 14.0f;
        const float y   = x - dc_prev_x_ + 0.992f * dc_prev_y_;
        dc_prev_x_ = x;
        dc_prev_y_ = y;
        const int32_t clamped = std::max<int32_t>(-32768, std::min<int32_t>(32767, static_cast<int32_t>(y)));
        out_pcm[i] = static_cast<int16_t>(clamped);

        next_us += (i & 1U) ? 63 : 62;
        const int64_t now_us = esp_timer_get_time();
        if (next_us > now_us) {
            delayMicroseconds(static_cast<uint32_t>(next_us - now_us));
        }
    }
    return num_samples;
#endif
}

void AudioManager::executePushToTalkSession() {
    // Half-duplex enforcement: guarantee speaker PWM is completely quiet before enabling mic
    if (play_timer_) {
        esp_timer_stop(reinterpret_cast<esp_timer_handle_t>(play_timer_));
    }
    ringClear();
    ledcWrite(hw2_cfg::kAudioLedcChannel, 0);
    playing_.store(false);

    std::string api_base, dev_id, token, ast_id;
    {
        AppState& st = AppState::instance();
        StateLock lock(st.mutex());
        api_base = st.prov.api_base_url;
        dev_id   = st.device_id;
        token    = st.prov.device_token;
        ast_id   = st.config.astronaut_id;
    }

    if (WiFi.status() != WL_CONNECTED || api_base.empty()) {
        setAppAudioFlags(false, false, "Offline (no API)");
        ptt_hold_active_.store(false);
        return;
    }

    const ParsedHttpUrl parsed = parseHttpBaseUrl(api_base);
    if (!parsed.valid) {
        setAppAudioFlags(false, false, "Invalid API URL");
        ptt_hold_active_.store(false);
        return;
    }

    if (!initMicHardware()) {
        setAppAudioFlags(false, false, "Mic init error");
        ptt_hold_active_.store(false);
        return;
    }

    recording_.store(true);
    setAppAudioFlags(true, false, "Listening (PTT)...");

    WiFiClient client;
    if (!client.connect(parsed.host.c_str(), parsed.port, 3500)) {
        deinitMicHardware();
        recording_.store(false);
        ptt_hold_active_.store(false);
        setAppAudioFlags(false, false, "API unreachable");
        return;
    }

    std::string path = parsed.base_path + "/api/v1/assistant/voice?speak=true";
    if (!ast_id.empty()) {
        path += "&astronaut_id=" + ast_id;
    }

    // Begin HTTP/1.1 chunked streaming of 16 kHz 16-bit mono PCM
    std::string req_hdr =
        "POST " + path + " HTTP/1.1\r\n"
        "Host: " + parsed.host + ":" + std::to_string(parsed.port) + "\r\n"
        "Content-Type: audio/L16;rate=16000\r\n"
        "Transfer-Encoding: chunked\r\n"
        "Connection: close\r\n";
    if (!token.empty()) {
        req_hdr += "Authorization: Device " + dev_id + ":" + token + "\r\n";
    }
    req_hdr += "\r\n";
    client.write(reinterpret_cast<const uint8_t*>(req_hdr.data()), req_hdr.size());

    // Discard initial 2 DMA settle frames (~32 ms)
    constexpr size_t kFrameSamples = 512;  // 32 ms @ 16 kHz = 1024 B
    int16_t frame[kFrameSamples];
    readMicFrame16k(frame, kFrameSamples);

    // 2-frame pre-roll buffer so initial consonant onset before VAD trigger is preserved
    int16_t preroll[2][kFrameSamples]{};
    size_t preroll_idx    = 0;
    size_t preroll_filled = 0;

    float noise_floor_rms      = 140.0f;
    bool vad_triggered         = false;
    uint32_t speech_frames     = 0;
    uint32_t silence_after_ms  = 0;
    const uint32_t start_ms    = millis();
    constexpr uint32_t kMaxPttDurationMs = 10000;  // 10 s safety cap

    auto sendPcmChunk = [&](const int16_t* pcm, size_t samples) -> bool {
        if (!client.connected()) return false;
        const size_t byte_len = samples * sizeof(int16_t);
        char hex_hdr[16];
        const int hlen = std::snprintf(hex_hdr, sizeof(hex_hdr), "%zx\r\n", byte_len);
        if (client.write(reinterpret_cast<const uint8_t*>(hex_hdr), static_cast<size_t>(hlen)) != static_cast<size_t>(hlen)) {
            return false;
        }
        if (client.write(reinterpret_cast<const uint8_t*>(pcm), byte_len) != byte_len) {
            return false;
        }
        return client.write(reinterpret_cast<const uint8_t*>("\r\n"), 2) == 2;
    };

    while (ptt_hold_active_.load() && (millis() - start_ms < kMaxPttDurationMs)) {
        const size_t got = readMicFrame16k(frame, kFrameSamples);
        if (got == 0) break;

        // Compute RMS energy for adaptive Voice Activity Detection
        uint64_t sum_sq = 0;
        for (size_t i = 0; i < got; ++i) {
            const int32_t s = frame[i];
            sum_sq += static_cast<uint64_t>(s * s);
        }
        const float rms = std::sqrt(static_cast<float>(sum_sq) / static_cast<float>(got));
        last_vad_rms_.store(static_cast<uint16_t>(std::min(65535.0f, rms)));

        const float vad_thresh = std::max(220.0f, noise_floor_rms * 2.4f);
        const bool is_speech   = (rms >= vad_thresh);

        if (!vad_triggered) {
            noise_floor_rms = 0.92f * noise_floor_rms + 0.08f * rms;
            if (is_speech) {
                vad_triggered = true;
                // Flush pre-roll frames first
                for (size_t p = 0; p < preroll_filled; ++p) {
                    const size_t idx = (preroll_filled == 2) ? ((preroll_idx + p) & 1U) : p;
                    sendPcmChunk(preroll[idx], kFrameSamples);
                }
                ++speech_frames;
                if (!sendPcmChunk(frame, got)) break;
            } else {
                std::memcpy(preroll[preroll_idx], frame, got * sizeof(int16_t));
                preroll_idx = (preroll_idx + 1) & 1U;
                if (preroll_filled < 2) ++preroll_filled;
            }
        } else {
            if (!sendPcmChunk(frame, got)) break;
            if (is_speech) {
                ++speech_frames;
                silence_after_ms = 0;
            } else {
                silence_after_ms += 32;
                // Auto-endpoint after 1.8 s of trailing silence once >= 320 ms speech captured
                if (speech_frames >= 10 && silence_after_ms >= 1800) {
                    break;
                }
            }
        }
    }

    deinitMicHardware();
    recording_.store(false);
    ptt_hold_active_.store(false);

    if (!vad_triggered || speech_frames < 3) {
        client.stop();
        setAppAudioFlags(false, false, "No speech (VAD)");
        return;
    }

    // Finalize chunked HTTP request body
    client.write(reinterpret_cast<const uint8_t*>("0\r\n\r\n"), 5);
    setAppAudioFlags(false, false, "AI thinking...");

    std::string req_id;
    {
        AppState& st = AppState::instance();
        StateLock lock(st.mutex());
        const uint32_t seq     = st.seq_gen.nextSeq();
        req_id                 = st.seq_gen.formatAssistantRequestId(seq);
        st.assistant_pending   = true;
        st.pending_req_id      = req_id;
        st.pending_question    = "[Voice PTT]";
        st.pending_req_sent_ms = millis();
    }

    // Read HTTP status line & headers (up to 28 s for local STT + LLM + TTS)
    const std::string status_line = readHttpLine(client, 28000);
    int http_code = 0;
    if (status_line.rfind("HTTP/1.", 0) == 0 && status_line.size() >= 12) {
        http_code = std::atoi(status_line.substr(9, 3).c_str());
    }

    bool chunked_resp = false;
    int content_len   = -1;
    while (client.connected() || client.available() > 0) {
        const std::string hline = readHttpLine(client, 4000);
        if (hline.empty()) break;
        if (hline.rfind("Transfer-Encoding:", 0) == 0 || hline.rfind("transfer-encoding:", 0) == 0) {
            if (hline.find("chunked") != std::string::npos) chunked_resp = true;
        } else if (hline.rfind("Content-Length:", 0) == 0 || hline.rfind("content-length:", 0) == 0) {
            content_len = std::atoi(hline.substr(15).c_str());
        }
    }

    std::string body;
    body.reserve(1024);
    if (chunked_resp) {
        while (body.size() < 4096) {
            const std::string clen_str = readHttpLine(client, 4000);
            if (clen_str.empty()) break;
            const size_t clen = static_cast<size_t>(std::strtoul(clen_str.c_str(), nullptr, 16));
            if (clen == 0) break;
            for (size_t i = 0; i < clen; ++i) {
                uint8_t b = 0;
                if (!readExactStream(client, &b, 1, 4000)) break;
                if (body.size() < 4096) body.push_back(static_cast<char>(b));
            }
            readHttpLine(client, 1000);  // trailing CRLF
        }
    } else {
        const uint32_t t0 = millis();
        while ((content_len < 0 || static_cast<int>(body.size()) < content_len) &&
               body.size() < 4096 && (millis() - t0 < 5000)) {
            if (client.available() > 0) {
                const int c = client.read();
                if (c >= 0) body.push_back(static_cast<char>(c));
            } else if (!client.connected()) {
                break;
            } else {
                vTaskDelay(pdMS_TO_TICKS(2));
            }
        }
    }
    client.stop();

    JsonDocument doc;
    const bool json_ok = !deserializeJson(doc, body);
    std::string play_url;

    {
        AppState& st = AppState::instance();
        StateLock lock(st.mutex());
        st.assistant_pending = false;

        AssistantTurn turn{};
        turn.request_id = req_id;
        if (http_code >= 200 && http_code < 300 && json_ok) {
            turn.question = doc["transcript"] | "[Voice query]";
            turn.answer   = doc["answer"] | (doc["text"] | "");
            turn.intent   = doc["intent"] | "voice";
            turn.audio_url = doc["audio_url"] | "";
            if (doc["latency_ms"].is<JsonObject>()) {
                turn.latency_ms = doc["latency_ms"]["total"] | 0;
            } else {
                turn.latency_ms = doc["latency_ms"] | 0;
            }
            if (doc["sources"].is<JsonArray>()) {
                for (JsonObject src : doc["sources"].as<JsonArray>()) {
                    AssistantCitation c{};
                    c.n     = src["n"] | 1;
                    c.title = src["title"] | "";
                    c.year  = src["year"] | 0;
                    turn.sources.push_back(std::move(c));
                }
            }
            play_url = turn.audio_url;
            st.audio_status_msg = "Voice OK";
        } else {
            turn.question = "[Voice PTT]";
            const char* detail = json_ok ? (doc["detail"] | static_cast<const char*>(nullptr)) : nullptr;
            turn.error = detail ? std::string(detail)
                                : ("Voice HTTP " + std::to_string(http_code));
            st.audio_status_msg = "Voice err " + std::to_string(http_code);
        }

        if (st.assistant_history.size() >= 10) st.assistant_history.pop_front();
        st.assistant_history.push_back(std::move(turn));
    }

    if (!play_url.empty()) {
        abort_playback_.store(false);
        executePlayUrl(play_url);
    }
}

}  // namespace hw2_app
