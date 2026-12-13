#pragma once

#include <Arduino.h>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <freertos/task.h>

#include <atomic>
#include <cstdint>
#include <string>

#include "hw_config.h"

namespace hw2_app {

// Tone pattern IDs dispatched via requestPlayTonePattern()
enum class TonePattern : uint8_t {
    NONE     = 0,
    AMBER    = 1,  // Caution double-chime (880 Hz -> 1046 Hz)
    RED      = 2,  // Warning urgent triple pulse (1568 Hz)
    SOS      = 3,  // Emergency alternating sirenchirp (1200 Hz / 1800 Hz)
    REMINDER = 4   // Gentle notification ping (1046 Hz -> 1318 Hz)
};

// Half-duplex Audio Subsystem (Core 0, Priority 4):
// - Capture: Push-to-Talk 16 kHz 16-bit mono PCM via I2S (INMP441 / SPH0645) or ADC1 (GPIO36)
//   with adaptive energy Voice Activity Detection (VAD) & 2-frame pre-roll, streamed via
//   chunked HTTP/1.1 POST (Content-Type: audio/L16;rate=16000) to /api/v1/assistant/voice.
// - Playback: Streaming HTTP GET of u8_16k WAV (or pcm16 converted on the fly) buffered in
//   a lock-free 16 KB SPSC ring buffer and output via 312.5 kHz 8-bit LEDC PWM on GPIO27
//   -> RC LPF (1 kOhm / 10 nF + 1 uF AC coupling) -> PAM8403 5V BTL amplifier.
// - Alert tones switch GPIO27 to a resonant 2.4 kHz square wave for a directly connected
//   passive piezo; the speech PWM carrier is restored after each tone pattern.
class AudioManager {
public:
    static AudioManager& instance();

    bool begin();
    void startTask();

    // Non-blocking commands callable from any task
    void startPushToTalk();
    void stopPushToTalk();
    void enqueuePlayUrl(const std::string& audio_url);
    void enqueueTonePattern(uint8_t pattern_id);
    void stopPlayback();

    bool isRecording() const { return recording_.load(); }
    bool isPlaying() const { return playing_.load(); }
    uint16_t lastVadRms() const { return last_vad_rms_.load(); }

    // Scales unsigned 8-bit PCM centered at 128 by volume_pct (clamped to HW2_AUDIO_MAX_VOLUME)
    static uint8_t scaleSampleU8(uint8_t raw_u8, uint8_t volume_pct);

private:
    AudioManager() = default;

    enum class CmdType : uint8_t {
        PTT_START = 1,
        PTT_STOP,
        PLAY_URL,
        PLAY_TONE,
        STOP_PLAYBACK
    };

    struct AudioCmd {
        CmdType type = CmdType::PLAY_TONE;
        uint8_t tone_id = 0;
        char url[192]{};
    };

    static void taskEntry(void* arg);
    void taskLoop();

    // Playback engine (16 KB SPSC ring buffer + esp_timer periodic 16 kHz feeder)
    static void playbackTimerCb(void* arg);
    void onPlaybackTick();
    void rampPwmLevel(uint8_t from_duty, uint8_t to_duty);
    size_t ringAvailableRead() const;
    size_t ringAvailableWrite() const;
    size_t ringWrite(const uint8_t* data, size_t len);
    void ringClear();

    void executePlayUrl(const std::string& raw_url);
    void executeTonePattern(uint8_t pattern_id);
    void pushToneSegment(float freq_hz, uint32_t duration_ms, uint8_t volume_pct);

    // Half-duplex microphone capture + Energy VAD + Chunked HTTP POST
    void executePushToTalkSession();
    bool initMicHardware();
    void deinitMicHardware();
    size_t readMicFrame16k(int16_t* out_pcm, size_t num_samples);

    QueueHandle_t cmd_q_     = nullptr;
    TaskHandle_t task_handle_ = nullptr;
    void* play_timer_        = nullptr;  // esp_timer_handle_t
    bool initialized_        = false;
    bool mic_hw_active_      = false;

    std::atomic<bool> recording_{false};
    std::atomic<bool> playing_{false};
    std::atomic<bool> ptt_hold_active_{false};
    std::atomic<bool> abort_playback_{false};
    std::atomic<uint8_t> cached_vol_pct_{70};
    std::atomic<uint16_t> last_vad_rms_{0};

    // 16 KB SPSC playback ring buffer (~1.02 s @ 16 kHz u8)
    static constexpr size_t kRingSize = 16384;
    uint8_t ring_buf_[kRingSize]{};
    volatile size_t ring_head_ = 0;
    volatile size_t ring_tail_ = 0;

    // SPH0645 / Analog mic DC-blocker filter state
    float dc_prev_x_ = 0.0f;
    float dc_prev_y_ = 0.0f;
};

}  // namespace hw2_app
