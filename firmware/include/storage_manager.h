#pragma once

#include <Arduino.h>
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>
#include <freertos/task.h>

#include <string>
#include <vector>

#include "app_state.h"
#include "hw2_core.h"

namespace hw2_app {

class StorageManager {
public:
    static StorageManager& instance();

    bool begin();
    void startTask();

    // NVS Provisioning (never hardcoded)
    void loadProvisioning(ProvisioningConfig& out);
    void saveProvisioning(const ProvisioningConfig& in);

    // LittleFS Cached State
    void loadCachedState();
    void markConfigDirty();
    void markBaselineDirty();
    void markRemindersDirty();
    void appendSosLog(const SosLogEntry& entry);
    void updateSosLogStatus(const std::string& event_id,
                            hw2::SosStatus st,
                            const std::string& by,
                            const std::string& note,
                            const std::string& at_utc);

    // Persistent Outbox (PROTOCOL.md §7.1: persisted BEFORE first transmission attempt)
    void enqueueReliable(hw2::OutboxRecord rec, bool flush_immediately = true);
    size_t acknowledgeOutbox(const std::vector<std::string>& msg_ids,
                             const std::vector<std::string>& event_ids,
                             const std::vector<std::string>& duplicates);
    bool peekNextReadyOutbox(uint64_t now_ms, hw2::OutboxRecord& out_rec);
    void markOutboxSent(const std::string& msg_id, uint64_t now_ms);
    bool dropOutboxRecord(const std::string& msg_id);
    size_t outboxDepth() const;
    std::vector<hw2::OutboxRecord> snapshotOutbox() const;

    // 1-Hz Vitals History Ring -> batched vitals.history (<= 2048 B envelopes)
    void appendHistorySample(const std::string& session_id, const HistorySampleRecord& rec);
    // Pops up to max_records for framing a vitals.history batch
    std::vector<HistorySampleRecord> popPendingHistoryBatch(size_t max_records, std::string& out_session_id);
    size_t pendingHistoryCount() const;

private:
    StorageManager();
    static void taskEntry(void* arg);
    void taskLoop();

    bool flushOutboxLocked();
    void loadOutboxLocked();
    void saveConfigFile();
    void saveBaselineFile();
    void saveRemindersFile();
    void saveSosLogFile();

    mutable SemaphoreHandle_t io_mtx_ = nullptr;
    TaskHandle_t task_handle_         = nullptr;
    bool fs_ready_                    = false;

    // Keep the RAM/disk queue small enough for the ESP32 to serialize safely.
    hw2::OutboxQueue outbox_{16};
    std::string history_session_id_;
    std::deque<HistorySampleRecord> pending_history_;

    volatile bool outbox_dirty_    = false;
    volatile bool config_dirty_    = false;
    volatile bool baseline_dirty_  = false;
    volatile bool reminders_dirty_ = false;
    volatile bool sos_log_dirty_   = false;
};

}  // namespace hw2_app
