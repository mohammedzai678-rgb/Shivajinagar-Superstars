#pragma once

#include <atomic>
#include <cstdint>
#include <functional>
#include <string>
#include <vector>

#include "hw2_core.h"

namespace hw2_app {

// Transport-independent uplink/downlink interface (PROTOCOL.md §3)
// Sensor, AlertEngine, Storage, and UI layers never depend on Wi-Fi or MQTT directly.
class ITransport {
public:
    using DownlinkCallback = std::function<void(const char* topic_suffix, const uint8_t* payload, size_t len)>;

    virtual ~ITransport() = default;
    virtual const char* name() const = 0;
    virtual bool isConnected() = 0;
    virtual void poll() = 0;
    virtual bool publishEnvelope(const char* topic_suffix,
                                 const std::string& envelope_json,
                                 bool retained = false) = 0;
    virtual void setDownlinkCallback(DownlinkCallback cb) { downlink_cb_ = std::move(cb); }

protected:
    DownlinkCallback downlink_cb_;
};

// BLE GATT Transport Stub (PROTOCOL.md §3: max 512 B per GATT write, fragmented with frag/nfrag)
class BleGattTransportStub : public ITransport {
public:
    static constexpr size_t kBleMaxMtuPayload = 420;  // Leaves headroom for frag/nfrag wrapper <= 512 B

    const char* name() const override { return "ble"; }
    bool isConnected() override { return gatt_subscribed_; }
    void poll() override {}

    // Segments arbitrary <=2048 B protocol envelope into <=512 B GATT frames with frag/nfrag metadata
    static std::vector<std::string> fragmentEnvelope(const std::string& envelope_json) {
        std::vector<std::string> frames;
        if (envelope_json.size() <= 512) {
            frames.push_back(envelope_json);
            return frames;
        }
        const size_t nfrag = (envelope_json.size() + kBleMaxMtuPayload - 1) / kBleMaxMtuPayload;
        for (size_t i = 0; i < nfrag; ++i) {
            const std::string chunk = envelope_json.substr(i * kBleMaxMtuPayload, kBleMaxMtuPayload);
            // Frame header carries frag (0-based) and nfrag per PROTOCOL.md §3
            std::string frame = "{\"frag\":" + std::to_string(i) +
                                ",\"nfrag\":" + std::to_string(nfrag) +
                                ",\"chunk_len\":" + std::to_string(chunk.size()) + "}";
            frames.push_back(std::move(frame));
        }
        return frames;
    }

    bool publishEnvelope(const char* /*topic_suffix*/,
                         const std::string& envelope_json,
                         bool /*retained*/) override {
        if (!gatt_subscribed_) return false;
        auto frames = fragmentEnvelope(envelope_json);
        last_fragment_count_ = frames.size();
        return !frames.empty();
    }

    size_t lastFragmentCount() const { return last_fragment_count_; }

private:
    bool gatt_subscribed_       = false;
    size_t last_fragment_count_ = 0;
};

class CommsManager {
public:
    static CommsManager& instance();

    void begin();
    void startTask();

    // High-level protocol actions (callable from any task via thread-safe queue)
    void publishLiveVitals();
    void flushHistoryBatches();
    void publishDeviceStatus(bool online = true);
    void enqueueSessionEvent(const std::string& session_id, bool is_start, uint32_t samples = 0);
    void enqueueAlertEvent(const hw2::AlertEvent& ev, const std::string& session_id);
    void enqueueSosEvent(const hw2::SosTransitionOut& tr);
    void enqueueReminderEvent(const hw2::ReminderEventOut& ev);
    void sendAssistantTypedRequest(const std::string& question, bool want_audio);

    // Invoked by wireless transports (MQTT / HTTP / BLE) on incoming downlink frames
    void handleDownlink(const char* topic_suffix, const uint8_t* data, size_t len);
    void onBleConnected();

private:
    CommsManager() = default;
    static void taskEntry(void* arg);
    void taskLoop();

    void ensureWifi();
    void ensureMqtt();
    void ensureNtp();
    void publishSyncRequest();
    void drainOutboxStep();
    void checkAssistantTimeout();

    bool sendEnvelope(const char* topic_suffix,
                      const std::string& json,
                      bool retained = false,
                      bool* out_permanent_reject = nullptr);
    bool postHttpTelemetry(const std::string& json, bool* out_permanent_reject = nullptr);
    void pollHttpSync();
    bool postHttpAssistantSync(const std::string& req_payload_json);

    void handleAckPayload(const uint8_t* data, size_t len);
};

}  // namespace hw2_app
