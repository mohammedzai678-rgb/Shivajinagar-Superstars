#pragma once

#include <array>
#include <cstdint>
#include <optional>
#include <string>
#include <vector>
#include "hw2_types.h"

namespace hw2 {

// ============================================================================
// 1. Civil UTC Calendar & ISO-8601 Helpers (Pure C++17, Howard Hinnant civil)
// ============================================================================

struct UtcDateTime {
    int year   = 1970;
    int month  = 1;
    int day    = 1;
    int hour   = 0;
    int minute = 0;
    int second = 0;
    int millis = 0;
};

UtcDateTime epochMsToUtc(int64_t epoch_ms);
int64_t utcToEpochMs(const UtcDateTime& dt);

// Formats ISO-8601 UTC with millisecond precision: "2026-12-09T13:05:04.123Z"
std::string formatIso8601UtcMs(int64_t epoch_ms);

// Formats compact UTC for IDs: "20261209T130504Z"
std::string formatCompactUtc(int64_t epoch_s);

// Parses ISO-8601 UTC ("YYYY-MM-DDTHH:MM:SSZ" or "YYYY-MM-DDTHH:MM:SS.mmmZ") -> epoch seconds
std::optional<int64_t> parseIso8601UtcSeconds(const std::string& iso);

// ============================================================================
// 2. Normative Identifier & Sequence Generator — PROTOCOL.md §1
// ============================================================================

std::string formatDeviceId(const uint8_t mac[6]);
std::string formatBootId(uint32_t rand32);
std::string formatSessionId(const std::string& device_id, int64_t epoch_s);
std::string formatSosEventId(const std::string& device_id, int64_t epoch_s, uint16_t rand16);
std::string formatAlertId(const std::string& device_id, int64_t epoch_s, MetricId metric, uint16_t rand16);
std::string formatUuidV4(uint32_t r0, uint32_t r1, uint32_t r2, uint32_t r3);

class SequenceGenerator {
public:
    SequenceGenerator() = default;
    SequenceGenerator(std::string device_id, std::string boot_id)
        : device_id_(std::move(device_id)), boot_id_(std::move(boot_id)) {}

    void configure(std::string device_id, std::string boot_id, uint32_t initial_seq = 1) {
        device_id_ = std::move(device_id);
        boot_id_   = std::move(boot_id);
        next_seq_  = (initial_seq == 0) ? 1 : initial_seq;
    }

    uint32_t nextSeq() { return next_seq_++; }
    uint32_t peekNextSeq() const { return next_seq_; }

    std::string formatMsgId(uint32_t seq) const;
    std::string formatAssistantRequestId(uint32_t seq) const;

    const std::string& deviceId() const { return device_id_; }
    const std::string& bootId() const { return boot_id_; }

private:
    std::string device_id_ = "HW2-000000000000";
    std::string boot_id_   = "00000000";
    uint32_t next_seq_     = 1;
};

// ============================================================================
// 3. Persistent Outbox Queue & Retry Policy — PROTOCOL.md §7
// ============================================================================

struct OutboxRecord {
    std::string msg_id;
    std::string event_id;       // Optional secondary ACK key (e.g. SOS event_id)
    std::string topic_suffix;   // e.g. "emergency/sos", "alerts/warning"
    std::string envelope_json;  // Full serialized protocol envelope (<= 2048 B)
    bool is_sos            = false;
    uint64_t created_ms    = 0;
    uint64_t last_sent_ms  = 0;
    uint32_t attempts      = 0;
};

class OutboxQueue {
public:
    explicit OutboxQueue(size_t max_entries = 128) : max_entries_(max_entries) {}

    // Computes retry delay in ms per PROTOCOL.md §7.2:
    // SOS: 5000 ms; others: 2000 -> 4000 -> 8000 -> 16000 -> 32000 -> 60000 ms
    static uint32_t computeRetryDelayMs(bool is_sos, uint32_t attempts);

    // Appends or updates existing SOS record; drops oldest non-SOS if full
    void enqueue(OutboxRecord rec);

    // Removes entries matching msg_ids, event_ids, or duplicates; returns number removed
    size_t acknowledge(const std::vector<std::string>& msg_ids,
                       const std::vector<std::string>& event_ids,
                       const std::vector<std::string>& duplicates = {});

    // Returns pointer to highest-priority ready record (SOS-first, then oldest-first)
    OutboxRecord* nextReady(uint64_t now_ms);
    void discard(OutboxRecord* record);

    // Marks a record as just transmitted at now_ms
    void markSent(const std::string& msg_id, uint64_t now_ms);

    size_t size() const { return records_.size(); }
    bool empty() const { return records_.empty(); }
    const std::vector<OutboxRecord>& records() const { return records_; }
    void setRecords(std::vector<OutboxRecord> recs) { records_ = std::move(recs); }
    void clear() { records_.clear(); }

private:
    size_t max_entries_ = 128;
    std::vector<OutboxRecord> records_;
};

// ============================================================================
// 4. Offline-Capable RTC Reminder Scheduler — PROTOCOL.md §5, §6.7, §6.13
// ============================================================================

struct ReminderItem {
    std::string reminder_id;
    std::string title;
    ReminderCategory category   = ReminderCategory::CUSTOM;
    int64_t due_epoch_s         = 0;
    ReminderStatus status       = ReminderStatus::SCHEDULED;
    ReminderRepeat repeat       = ReminderRepeat::NONE;
    uint32_t repeat_interval_min = 0;
    int64_t snooze_until_s      = 0;
    std::string notes;
    std::string created_by      = "device";
    int64_t updated_epoch_s     = 0;
};

struct ReminderEventOut {
    std::string event_id;
    std::string reminder_id;
    ReminderAction action = ReminderAction::UPDATED;
    int64_t at_epoch_s    = 0;
    int64_t snooze_until_s = 0;
    bool include_reminder = false;
    ReminderItem reminder;
};

class ReminderScheduler {
public:
    static constexpr size_t kMaxReminders = 32;

    // Evaluates due/snoozed transitions against current UTC epoch seconds
    std::vector<ReminderEventOut> tick(int64_t now_epoch_s,
                                       uint32_t r0 = 0x12345678,
                                       uint32_t r1 = 0x9abcdef0);

    // Local user actions (all work offline and emit ReminderEventOut for outbox)
    ReminderEventOut createLocal(const ReminderItem& item, int64_t now_epoch_s,
                                 uint32_t e0, uint32_t e1, uint32_t e2, uint32_t e3);
    std::optional<ReminderEventOut> snooze(const std::string& reminder_id,
                                           int64_t now_epoch_s,
                                           uint32_t snooze_minutes,
                                           uint32_t e0, uint32_t e1, uint32_t e2, uint32_t e3);
    std::optional<ReminderEventOut> complete(const std::string& reminder_id,
                                             int64_t now_epoch_s,
                                             uint32_t e0, uint32_t e1, uint32_t e2, uint32_t e3);
    std::optional<ReminderEventOut> dismiss(const std::string& reminder_id,
                                            int64_t now_epoch_s,
                                            uint32_t e0, uint32_t e1, uint32_t e2, uint32_t e3);

    // Synchronizes down/reminders snapshot from server
    void applySnapshot(uint32_t server_version, const std::vector<ReminderItem>& server_items);

    const std::vector<ReminderItem>& items() const { return items_; }
    void setItems(std::vector<ReminderItem> items) { items_ = std::move(items); }
    uint32_t serverVersion() const { return server_version_; }
    size_t countDue() const;

private:
    ReminderItem* findMutable(const std::string& id);
    void advanceOrClose(ReminderItem& item, ReminderStatus terminal_status);

    uint32_t server_version_ = 0;
    std::vector<ReminderItem> items_;
};

// ============================================================================
// 5. SOS Emergency State Machine — PROTOCOL.md §5, §6.6, §6.12, §7.5
// ============================================================================

struct SosTransitionOut {
    bool emit_sos_event = false;  // True when active or cancel_requested must be queued
    std::string event_id;
    SosStatus status    = SosStatus::NONE;
    SosTrigger trigger  = SosTrigger::BUTTON;
    int64_t triggered_epoch_s = 0;
    uint32_t attempt    = 1;
};

class SosStateMachine {
public:
    static constexpr uint32_t kHoldToArmMs = 1300;   // 1.3 s press-and-hold
    static constexpr uint32_t kCountdownMs = 5000;   // 5.0 s visible countdown

    void reset();

    // Press-and-hold lifecycle (hardware button or touch SOS hold)
    void onHoldStart(SosTrigger trigger, uint64_t now_ms);
    void onHoldRelease(uint64_t now_ms);

    // Immediate countdown start (e.g. auto_fall escalation or touch confirmation)
    void startCountdown(SosTrigger trigger, uint64_t now_ms);

    // Periodic tick (call at >= 10 Hz for smooth UI progress & accurate timing)
    SosTransitionOut update(uint64_t now_ms,
                            int64_t now_epoch_s,
                            const std::string& device_id,
                            uint16_t rand16);

    // Cancel behaviour:
    // - During ARMING or COUNTDOWN: aborts locally cleanly (no transmission).
    // - Once ACTIVE / RECEIVED / ACKNOWLEDGED: NEVER silently cancels! Transitions
    //   to CANCEL_REQUESTED and emits sos.event with status="cancel_requested".
    SosTransitionOut cancelOrRequestCancel(int64_t now_epoch_s);

    // Server ACK of initial active sos.event (marks active -> received if still active)
    void onServerAck(const std::string& event_id);

    // Downlink down/sos update from Mission Control operator
    bool onServerStatus(const std::string& event_id,
                        SosStatus new_status,
                        const std::string& by,
                        const std::string& note,
                        const std::string& at_iso);

    // Dismisses resolved banner locally ONLY after operator has resolved it
    bool clearIfResolved();

    SosStatus status() const { return status_; }
    SosTrigger trigger() const { return trigger_; }
    const std::string& eventId() const { return event_id_; }
    int64_t triggeredEpochS() const { return triggered_epoch_s_; }
    const std::string& operatorBy() const { return operator_by_; }
    const std::string& operatorNote() const { return operator_note_; }
    const std::string& operatorAt() const { return operator_at_; }

    uint32_t holdProgressMs(uint64_t now_ms) const;
    uint32_t countdownRemainingMs(uint64_t now_ms) const;
    bool isOpenIncident() const {
        return status_ == SosStatus::ACTIVE ||
               status_ == SosStatus::RECEIVED ||
               status_ == SosStatus::ACKNOWLEDGED ||
               status_ == SosStatus::CANCEL_REQUESTED;
    }

private:
    SosStatus status_          = SosStatus::NONE;
    SosTrigger trigger_        = SosTrigger::BUTTON;
    bool holding_              = false;
    uint64_t state_started_ms_ = 0;

    std::string event_id_;
    int64_t triggered_epoch_s_ = 0;
    uint32_t attempt_          = 0;

    std::string operator_by_;
    std::string operator_note_;
    std::string operator_at_;
};

}  // namespace hw2
