#include "app_state.h"

#include <esp_system.h>
#include <algorithm>
#include <cmath>

namespace hw2_app {

AppState& AppState::instance() {
    static AppState s_instance;
    return s_instance;
}

AppState::AppState() {
    mtx_ = xSemaphoreCreateRecursiveMutex();
    waveform_ring.fill(0);
}

void AppState::initIdentity() {
    StateLock lock(mtx_);
    uint64_t efuse_mac = ESP.getEfuseMac();
    uint8_t mac[6];
    // ESP.getEfuseMac() returns MAC with byte 0 in lowest bits
    mac[0] = static_cast<uint8_t>((efuse_mac >> 0) & 0xFF);
    mac[1] = static_cast<uint8_t>((efuse_mac >> 8) & 0xFF);
    mac[2] = static_cast<uint8_t>((efuse_mac >> 16) & 0xFF);
    mac[3] = static_cast<uint8_t>((efuse_mac >> 24) & 0xFF);
    mac[4] = static_cast<uint8_t>((efuse_mac >> 32) & 0xFF);
    mac[5] = static_cast<uint8_t>((efuse_mac >> 40) & 0xFF);

    device_id = hw2::formatDeviceId(mac);
    boot_id   = hw2::formatBootId(esp_random());
    seq_gen.configure(device_id, boot_id, 1);
}

int64_t AppState::nowUtcMs() const {
    const uint64_t up_ms = millis();
    portENTER_CRITICAL(&time_spinlock_);
    const hw2::TimeSource src = time_src_;
    const int64_t base_ep     = base_epoch_ms_;
    const uint64_t base_up    = base_uptime_ms_;
    portEXIT_CRITICAL(&time_spinlock_);

    if (src == hw2::TimeSource::UPTIME) {
        // PROTOCOL.md §2: no RTC -> 1970-01-01T00:00:00Z + uptime
        return static_cast<int64_t>(up_ms);
    }
    const int64_t delta = static_cast<int64_t>(up_ms - base_up);
    return base_ep + delta;
}

int64_t AppState::nowUtcSeconds() const {
    return nowUtcMs() / 1000;
}

std::string AppState::nowIso8601Utc() const {
    return hw2::formatIso8601UtcMs(nowUtcMs());
}

hw2::TimeSource AppState::timeSource() const {
    portENTER_CRITICAL(&time_spinlock_);
    const hw2::TimeSource src = time_src_;
    portEXIT_CRITICAL(&time_spinlock_);
    return src;
}

void AppState::setTimeFromNtp(int64_t epoch_s) {
    const uint64_t up_ms = millis();
    portENTER_CRITICAL(&time_spinlock_);
    base_epoch_ms_  = epoch_s * 1000;
    base_uptime_ms_ = up_ms;
    time_src_       = hw2::TimeSource::NTP;
    portEXIT_CRITICAL(&time_spinlock_);
}

void AppState::setTimeFromRtc(int64_t epoch_s, bool osf_flag) {
    const uint64_t up_ms = millis();
    portENTER_CRITICAL(&time_spinlock_);
    // Do not downgrade an active NTP sync on this boot
    if (time_src_ != hw2::TimeSource::NTP) {
        base_epoch_ms_  = epoch_s * 1000;
        base_uptime_ms_ = up_ms;
        time_src_       = osf_flag ? hw2::TimeSource::RTC_UNSYNCED : hw2::TimeSource::RTC;
    }
    portEXIT_CRITICAL(&time_spinlock_);
}

void AppState::setTimeFromServerOrCli(int64_t epoch_s) {
    const uint64_t up_ms = millis();
    portENTER_CRITICAL(&time_spinlock_);
    base_epoch_ms_  = epoch_s * 1000;
    base_uptime_ms_ = up_ms;
    if (time_src_ != hw2::TimeSource::NTP) {
        time_src_ = hw2::TimeSource::RTC;
    }
    portEXIT_CRITICAL(&time_spinlock_);
}

void AppState::pushWaveformPoint(float filtered_ir) {
    // Decimate 100 Hz -> 25 Hz (every 4th sample)
    ++wf_decim_;
    if (wf_decim_ < 4) return;
    wf_decim_ = 0;

    float clamped = std::max(-2000.0f, std::min(2000.0f, filtered_ir));
    waveform_ring[waveform_head] = static_cast<int16_t>(clamped);
    waveform_head = (waveform_head + 1) % kWaveformPoints;
}

}  // namespace hw2_app
