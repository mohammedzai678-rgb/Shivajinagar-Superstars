#include "hw2_protocol_ids.h"

#include <algorithm>
#include <cstdio>
#include <cstdlib>

namespace hw2 {

namespace {

// Howard Hinnant's civil_from_days / days_from_civil (public domain algorithm)
void civilFromDays(int64_t z, int& y, int& m, int& d) {
    z += 719468;
    const int64_t era = (z >= 0 ? z : z - 146096) / 146097;
    const uint32_t doe = static_cast<uint32_t>(z - era * 146097);
    const uint32_t yoe = (doe - doe / 1460 + doe / 36524 - doe / 146096) / 365;
    y = static_cast<int>(yoe) + static_cast<int>(era) * 400;
    const uint32_t doy = doe - (365 * yoe + yoe / 4 - yoe / 100);
    const uint32_t mp = (5 * doy + 2) / 153;
    d = static_cast<int>(doy - (153 * mp + 2) / 5 + 1);
    m = static_cast<int>(mp < 10 ? mp + 3 : mp - 9);
    y += (m <= 2) ? 1 : 0;
}

int64_t daysFromCivil(int y, int m, int d) {
    y -= (m <= 2) ? 1 : 0;
    const int64_t era = (y >= 0 ? y : y - 399) / 400;
    const uint32_t yoe = static_cast<uint32_t>(y - era * 400);
    const uint32_t mp = static_cast<uint32_t>(m > 2 ? m - 3 : m + 9);
    const uint32_t doy = (153 * mp + 2) / 5 + static_cast<uint32_t>(d) - 1;
    const uint32_t doe = yoe * 365 + yoe / 4 - yoe / 100 + doy;
    return era * 146097 + static_cast<int64_t>(doe) - 719468;
}

}  // namespace

// ============================================================================
// 1. Civil UTC Calendar & ISO-8601 Helpers
// ============================================================================

UtcDateTime epochMsToUtc(int64_t epoch_ms) {
    if (epoch_ms < 0) epoch_ms = 0;
    const int64_t total_s = epoch_ms / 1000;
    const int millis      = static_cast<int>(epoch_ms % 1000);
    const int64_t days    = total_s / 86400;
    const int rem_s       = static_cast<int>(total_s % 86400);

    UtcDateTime dt{};
    civilFromDays(days, dt.year, dt.month, dt.day);
    dt.hour   = rem_s / 3600;
    dt.minute = (rem_s % 3600) / 60;
    dt.second = rem_s % 60;
    dt.millis = millis;
    return dt;
}

int64_t utcToEpochMs(const UtcDateTime& dt) {
    const int64_t days = daysFromCivil(dt.year, dt.month, dt.day);
    const int64_t secs = days * 86400 +
                         static_cast<int64_t>(dt.hour) * 3600 +
                         static_cast<int64_t>(dt.minute) * 60 +
                         static_cast<int64_t>(dt.second);
    return secs * 1000 + dt.millis;
}

std::string formatIso8601UtcMs(int64_t epoch_ms) {
    const UtcDateTime dt = epochMsToUtc(epoch_ms);
    char buf[32];
    std::snprintf(buf, sizeof(buf), "%04d-%02d-%02dT%02d:%02d:%02d.%03dZ",
                  dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second, dt.millis);
    return std::string(buf);
}

std::string formatCompactUtc(int64_t epoch_s) {
    const UtcDateTime dt = epochMsToUtc(epoch_s * 1000);
    char buf[24];
    std::snprintf(buf, sizeof(buf), "%04d%02d%02dT%02d%02d%02dZ",
                  dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second);
    return std::string(buf);
}

std::optional<int64_t> parseIso8601UtcSeconds(const std::string& iso) {
    if (iso.size() < 19) return std::nullopt;
    int y = 0, mo = 0, d = 0, h = 0, mi = 0, s = 0;
    if (std::sscanf(iso.c_str(), "%4d-%2d-%2dT%2d:%2d:%2d", &y, &mo, &d, &h, &mi, &s) != 6) {
        return std::nullopt;
    }
    if (y < 1970 || mo < 1 || mo > 12 || d < 1 || d > 31 ||
        h < 0 || h > 23 || mi < 0 || mi > 59 || s < 0 || s > 60) {
        return std::nullopt;
    }
    UtcDateTime dt{y, mo, d, h, mi, s, 0};
    return utcToEpochMs(dt) / 1000;
}

// ============================================================================
// 2. Normative Identifiers — PROTOCOL.md §1
// ============================================================================

std::string formatDeviceId(const uint8_t mac[6]) {
    char buf[24];
    std::snprintf(buf, sizeof(buf), "HW2-%02X%02X%02X%02X%02X%02X",
                  mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
    return std::string(buf);
}

std::string formatBootId(uint32_t rand32) {
    char buf[12];
    std::snprintf(buf, sizeof(buf), "%08x", rand32);
    return std::string(buf);
}

std::string formatSessionId(const std::string& device_id, int64_t epoch_s) {
    return "SES-" + device_id + "-" + formatCompactUtc(epoch_s);
}

std::string formatSosEventId(const std::string& device_id, int64_t epoch_s, uint16_t rand16) {
    char hex4[8];
    std::snprintf(hex4, sizeof(hex4), "%04x", rand16);
    return "SOS-" + device_id + "-" + formatCompactUtc(epoch_s) + "-" + hex4;
}

std::string formatAlertId(const std::string& device_id, int64_t epoch_s, MetricId metric, uint16_t rand16) {
    char hex4[8];
    std::snprintf(hex4, sizeof(hex4), "%04x", rand16);
    return "ALR-" + device_id + "-" + formatCompactUtc(epoch_s) + "-" + toString(metric) + "-" + hex4;
}

std::string formatUuidV4(uint32_t r0, uint32_t r1, uint32_t r2, uint32_t r3) {
    // Enforce version 4 (0100) and RFC 4122 variant (10xx)
    r1 = (r1 & 0xFFFF0FFFU) | 0x00004000U;
    r2 = (r2 & 0x3FFFFFFFU) | 0x80000000U;
    char buf[40];
    std::snprintf(buf, sizeof(buf), "%08x-%04x-%04x-%04x-%04x%08x",
                  r0,
                  (r1 >> 16) & 0xFFFFU,
                  r1 & 0xFFFFU,
                  (r2 >> 16) & 0xFFFFU,
                  r2 & 0xFFFFU,
                  r3);
    return std::string(buf);
}

std::string SequenceGenerator::formatMsgId(uint32_t seq) const {
    return device_id_ + ":" + boot_id_ + ":" + std::to_string(seq);
}

std::string SequenceGenerator::formatAssistantRequestId(uint32_t seq) const {
    return "REQ-" + device_id_ + "-" + boot_id_ + "-" + std::to_string(seq);
}

// ============================================================================
// 3. Persistent Outbox Queue & Retry Policy — PROTOCOL.md §7
// ============================================================================

uint32_t OutboxQueue::computeRetryDelayMs(bool is_sos, uint32_t attempts) {
    if (attempts == 0) return 0;
    if (is_sos) return 5000;  // Resend SOS every 5 s until server ACK
    // Exponential backoff: 2 s -> 4 s -> 8 s -> 16 s -> 32 s -> max 60 s
    const uint32_t shift = (attempts - 1) < 5 ? (attempts - 1) : 5;
    const uint32_t delay = 2000U << shift;
    return (delay > 60000U) ? 60000U : delay;
}

void OutboxQueue::enqueue(OutboxRecord rec) {
    // Deduplicate on msg_id
    for (auto& existing : records_) {
        if (existing.msg_id == rec.msg_id) {
            existing = std::move(rec);
            return;
        }
    }
    if (records_.size() >= max_entries_) {
        // Evict oldest non-SOS entry; never evict an active SOS entry
        auto it = std::find_if(records_.begin(), records_.end(),
                               [](const OutboxRecord& r) { return !r.is_sos; });
        if (it != records_.end()) {
            records_.erase(it);
        } else {
            records_.erase(records_.begin());
        }
    }
    records_.push_back(std::move(rec));
}

size_t OutboxQueue::acknowledge(const std::vector<std::string>& msg_ids,
                                const std::vector<std::string>& event_ids,
                                const std::vector<std::string>& duplicates) {
    auto matches = [&](const OutboxRecord& r) {
        for (const auto& m : msg_ids) {
            if (!m.empty() && r.msg_id == m) return true;
        }
        for (const auto& d : duplicates) {
            if (!d.empty() && (r.msg_id == d || (!r.event_id.empty() && r.event_id == d))) return true;
        }
        for (const auto& e : event_ids) {
            if (!e.empty() && !r.event_id.empty() && r.event_id == e) return true;
        }
        return false;
    };

    const size_t before = records_.size();
    records_.erase(std::remove_if(records_.begin(), records_.end(), matches), records_.end());
    return before - records_.size();
}

OutboxRecord* OutboxQueue::nextReady(uint64_t now_ms) {
    auto is_ready = [&](const OutboxRecord& r) {
        if (r.attempts == 0) return true;
        const uint32_t wait_ms = computeRetryDelayMs(r.is_sos, r.attempts);
        return (now_ms >= r.last_sent_ms + wait_ms);
    };

    // Priority 1: SOS entries oldest-first (PROTOCOL.md §7.4)
    for (auto& r : records_) {
        if (r.is_sos && is_ready(r)) return &r;
    }
    // Priority 2: Other reliable messages oldest-first
    for (auto& r : records_) {
        if (!r.is_sos && is_ready(r)) return &r;
    }
    return nullptr;
}

void OutboxQueue::discard(OutboxRecord* record) {
    if (!record) return;
    const auto it = std::find_if(records_.begin(), records_.end(),
                                 [record](const OutboxRecord& item) { return &item == record; });
    if (it != records_.end()) records_.erase(it);
}

void OutboxQueue::markSent(const std::string& msg_id, uint64_t now_ms) {
    for (auto& r : records_) {
        if (r.msg_id == msg_id) {
            r.last_sent_ms = now_ms;
            ++r.attempts;
            return;
        }
    }
}

// ============================================================================
// 4. Offline-Capable RTC Reminder Scheduler
// ============================================================================

ReminderItem* ReminderScheduler::findMutable(const std::string& id) {
    for (auto& item : items_) {
        if (item.reminder_id == id) return &item;
    }
    return nullptr;
}

void ReminderScheduler::advanceOrClose(ReminderItem& item, ReminderStatus terminal_status) {
    if (item.repeat == ReminderRepeat::DAILY) {
        do {
            item.due_epoch_s += 86400;
        } while (item.due_epoch_s <= item.updated_epoch_s);
        item.snooze_until_s = 0;
        item.status = ReminderStatus::SCHEDULED;
    } else if (item.repeat == ReminderRepeat::INTERVAL && item.repeat_interval_min > 0) {
        item.due_epoch_s = std::max(item.due_epoch_s, item.updated_epoch_s) +
                           static_cast<int64_t>(item.repeat_interval_min) * 60;
        item.snooze_until_s = 0;
        item.status = ReminderStatus::SCHEDULED;
    } else {
        item.status = terminal_status;
        item.snooze_until_s = 0;
    }
}

std::vector<ReminderEventOut> ReminderScheduler::tick(int64_t now_epoch_s,
                                                      uint32_t r0,
                                                      uint32_t r1) {
    std::vector<ReminderEventOut> events;
    if (now_epoch_s <= 0) return events;

    uint32_t counter = 1;
    for (auto& item : items_) {
        bool fired = false;
        if (item.status == ReminderStatus::SCHEDULED &&
            item.due_epoch_s > 0 && now_epoch_s >= item.due_epoch_s) {
            item.status = ReminderStatus::DUE;
            fired = true;
        } else if (item.status == ReminderStatus::SNOOZED &&
                   item.snooze_until_s > 0 && now_epoch_s >= item.snooze_until_s) {
            item.status = ReminderStatus::DUE;
            item.snooze_until_s = 0;
            fired = true;
        }

        if (fired) {
            item.updated_epoch_s = now_epoch_s;
            ReminderEventOut ev{};
            ev.event_id = formatUuidV4(r0 ^ counter, r1 + counter,
                                       static_cast<uint32_t>(now_epoch_s), counter * 0x9E3779B9U);
            ++counter;
            ev.reminder_id = item.reminder_id;
            ev.action      = ReminderAction::FIRED;
            ev.at_epoch_s  = now_epoch_s;
            events.push_back(std::move(ev));
        }
    }
    return events;
}

ReminderEventOut ReminderScheduler::createLocal(const ReminderItem& item, int64_t now_epoch_s,
                                                uint32_t e0, uint32_t e1, uint32_t e2, uint32_t e3) {
    ReminderItem copy = item;
    if (copy.reminder_id.empty()) {
        copy.reminder_id = formatUuidV4(e0 ^ 0xA5A5A5A5U, e1, e2, e3 ^ 0x5A5A5A5AU);
    }
    copy.status          = ReminderStatus::SCHEDULED;
    copy.created_by      = "device";
    copy.updated_epoch_s = now_epoch_s;

    if (items_.size() >= kMaxReminders) {
        // Replace oldest completed/dismissed/cancelled item first
        auto it = std::find_if(items_.begin(), items_.end(), [](const ReminderItem& r) {
            return r.status == ReminderStatus::COMPLETED ||
                   r.status == ReminderStatus::DISMISSED ||
                   r.status == ReminderStatus::CANCELLED;
        });
        if (it != items_.end()) {
            items_.erase(it);
        } else {
            items_.erase(items_.begin());
        }
    }
    items_.push_back(copy);

    ReminderEventOut ev{};
    ev.event_id         = formatUuidV4(e0, e1, e2, e3);
    ev.reminder_id      = copy.reminder_id;
    ev.action           = ReminderAction::CREATED;
    ev.at_epoch_s       = now_epoch_s;
    ev.include_reminder = true;
    ev.reminder         = copy;
    return ev;
}

std::optional<ReminderEventOut> ReminderScheduler::snooze(const std::string& reminder_id,
                                                          int64_t now_epoch_s,
                                                          uint32_t snooze_minutes,
                                                          uint32_t e0, uint32_t e1, uint32_t e2, uint32_t e3) {
    ReminderItem* item = findMutable(reminder_id);
    if (!item) return std::nullopt;

    item->status          = ReminderStatus::SNOOZED;
    item->snooze_until_s  = now_epoch_s + static_cast<int64_t>(snooze_minutes) * 60;
    item->updated_epoch_s = now_epoch_s;

    ReminderEventOut ev{};
    ev.event_id       = formatUuidV4(e0, e1, e2, e3);
    ev.reminder_id    = reminder_id;
    ev.action         = ReminderAction::SNOOZED;
    ev.at_epoch_s     = now_epoch_s;
    ev.snooze_until_s = item->snooze_until_s;
    return ev;
}

std::optional<ReminderEventOut> ReminderScheduler::complete(const std::string& reminder_id,
                                                            int64_t now_epoch_s,
                                                            uint32_t e0, uint32_t e1, uint32_t e2, uint32_t e3) {
    ReminderItem* item = findMutable(reminder_id);
    if (!item) return std::nullopt;

    item->updated_epoch_s = now_epoch_s;
    advanceOrClose(*item, ReminderStatus::COMPLETED);

    ReminderEventOut ev{};
    ev.event_id    = formatUuidV4(e0, e1, e2, e3);
    ev.reminder_id = reminder_id;
    ev.action      = ReminderAction::COMPLETED;
    ev.at_epoch_s  = now_epoch_s;
    return ev;
}

std::optional<ReminderEventOut> ReminderScheduler::dismiss(const std::string& reminder_id,
                                                           int64_t now_epoch_s,
                                                           uint32_t e0, uint32_t e1, uint32_t e2, uint32_t e3) {
    ReminderItem* item = findMutable(reminder_id);
    if (!item) return std::nullopt;

    item->status = ReminderStatus::DISMISSED;
    item->snooze_until_s = 0;
    item->updated_epoch_s = now_epoch_s;

    ReminderEventOut ev{};
    ev.event_id    = formatUuidV4(e0, e1, e2, e3);
    ev.reminder_id = reminder_id;
    ev.action      = ReminderAction::DISMISSED;
    ev.at_epoch_s  = now_epoch_s;
    return ev;
}

void ReminderScheduler::applySnapshot(uint32_t server_version,
                                      const std::vector<ReminderItem>& server_items) {
    // Ignore an older snapshot so delayed network packets cannot restore stale reminders.
    if (server_version < server_version_) return;
    server_version_ = server_version;
    std::vector<ReminderItem> merged;
    merged.reserve(std::min(kMaxReminders, server_items.size()));

    for (const auto& srv : server_items) {
        if (srv.status == ReminderStatus::COMPLETED ||
            srv.status == ReminderStatus::DISMISSED ||
            srv.status == ReminderStatus::CANCELLED) continue;
        if (merged.size() >= kMaxReminders) break;
        ReminderItem copy = srv;
        if (const ReminderItem* local = findMutable(srv.reminder_id)) {
            // A terminal local action is a tombstone: never revive it from a
            // delayed snapshot, even when the watch clock is behind the server.
            if (local->status == ReminderStatus::COMPLETED ||
                local->status == ReminderStatus::DISMISSED ||
                local->status == ReminderStatus::CANCELLED ||
                local->updated_epoch_s > srv.updated_epoch_s) {
                copy = *local;
            }
        }
        // The server snapshot confirms this reminder is no longer an offline-only create.
        // Preserve local state where needed, but don't retain it after a later server delete.
        copy.created_by = "server";
        if (copy.status == ReminderStatus::COMPLETED ||
            copy.status == ReminderStatus::DISMISSED ||
            copy.status == ReminderStatus::CANCELLED) continue;
        merged.push_back(std::move(copy));
    }

    // Retain active offline-created items that have not reached the server yet.
    for (const auto& local : items_) {
        if (merged.size() >= kMaxReminders) break;
        if (local.created_by == "device" &&
            local.status != ReminderStatus::COMPLETED &&
            local.status != ReminderStatus::DISMISSED &&
            local.status != ReminderStatus::CANCELLED) {
            const bool found = std::any_of(merged.begin(), merged.end(), [&](const ReminderItem& m) {
                return m.reminder_id == local.reminder_id;
            });
            if (!found) {
                merged.push_back(local);
            }
        }
    }

    items_ = std::move(merged);
}

size_t ReminderScheduler::countDue() const {
    size_t c = 0;
    for (const auto& item : items_) {
        if (item.status == ReminderStatus::DUE) ++c;
    }
    return c;
}

// ============================================================================
// 5. SOS Emergency State Machine
// ============================================================================

void SosStateMachine::reset() {
    status_            = SosStatus::NONE;
    trigger_           = SosTrigger::BUTTON;
    holding_           = false;
    state_started_ms_  = 0;
    event_id_.clear();
    triggered_epoch_s_ = 0;
    attempt_           = 0;
    operator_by_.clear();
    operator_note_.clear();
    operator_at_.clear();
}

void SosStateMachine::onHoldStart(SosTrigger trigger, uint64_t now_ms) {
    if (isOpenIncident() || status_ == SosStatus::COUNTDOWN) {
        return;  // Already armed or active
    }
    if (status_ == SosStatus::RESOLVED) {
        reset();
    }
    status_           = SosStatus::ARMING;
    trigger_          = trigger;
    holding_          = true;
    state_started_ms_ = now_ms;
}

void SosStateMachine::onHoldRelease(uint64_t /*now_ms*/) {
    holding_ = false;
    if (status_ == SosStatus::ARMING) {
        // Released before the configured hold duration completes -> abort cleanly
        status_ = SosStatus::NONE;
    }
}

void SosStateMachine::startCountdown(SosTrigger trigger, uint64_t now_ms) {
    if (isOpenIncident() || status_ == SosStatus::COUNTDOWN) {
        return;
    }
    if (status_ == SosStatus::RESOLVED) {
        reset();
    }
    status_           = SosStatus::COUNTDOWN;
    trigger_          = trigger;
    holding_          = false;
    state_started_ms_ = now_ms;
}

SosTransitionOut SosStateMachine::update(uint64_t now_ms,
                                         int64_t now_epoch_s,
                                         const std::string& device_id,
                                         uint16_t rand16) {
    SosTransitionOut out{};

    if (status_ == SosStatus::ARMING) {
        if (!holding_) {
            status_ = SosStatus::NONE;
        } else if (now_ms >= state_started_ms_ + kHoldToArmMs) {
            status_           = SosStatus::COUNTDOWN;
            state_started_ms_ = now_ms;
            holding_          = false;
        }
    } else if (status_ == SosStatus::COUNTDOWN) {
        if (now_ms >= state_started_ms_ + kCountdownMs) {
            status_            = SosStatus::ACTIVE;
            triggered_epoch_s_ = now_epoch_s;
            event_id_          = formatSosEventId(device_id, now_epoch_s, rand16);
            attempt_           = 1;
            operator_by_.clear();
            operator_note_.clear();
            operator_at_.clear();

            out.emit_sos_event    = true;
            out.event_id          = event_id_;
            out.status            = SosStatus::ACTIVE;
            out.trigger           = trigger_;
            out.triggered_epoch_s = triggered_epoch_s_;
            out.attempt           = attempt_;
        }
    }

    out.status = status_;
    return out;
}

SosTransitionOut SosStateMachine::cancelOrRequestCancel(int64_t /*now_epoch_s*/) {
    SosTransitionOut out{};
    if (status_ == SosStatus::ARMING || status_ == SosStatus::COUNTDOWN) {
        // Pre-transmission cancel: aborts cleanly with zero network traffic
        status_  = SosStatus::NONE;
        holding_ = false;
        out.status = status_;
        return out;
    }

    if (status_ == SosStatus::ACTIVE ||
        status_ == SosStatus::RECEIVED ||
        status_ == SosStatus::ACKNOWLEDGED) {
        // Post-transmission cancel: NEVER silently closes!
        // Emits cancel_requested and remains open until Mission Control resolves.
        status_ = SosStatus::CANCEL_REQUESTED;
        ++attempt_;
        out.emit_sos_event    = true;
        out.event_id          = event_id_;
        out.status            = SosStatus::CANCEL_REQUESTED;
        out.trigger           = trigger_;
        out.triggered_epoch_s = triggered_epoch_s_;
        out.attempt           = attempt_;
        return out;
    }

    out.status = status_;
    return out;
}

void SosStateMachine::onServerAck(const std::string& ack_event_id) {
    if (!event_id_.empty() && event_id_ == ack_event_id && status_ == SosStatus::ACTIVE) {
        status_ = SosStatus::RECEIVED;
    }
}

bool SosStateMachine::onServerStatus(const std::string& srv_event_id,
                                     SosStatus new_status,
                                     const std::string& by,
                                     const std::string& note,
                                     const std::string& at_iso) {
    if (event_id_.empty() || srv_event_id != event_id_) {
        return false;
    }
    if (new_status == SosStatus::RECEIVED ||
        new_status == SosStatus::ACKNOWLEDGED ||
        new_status == SosStatus::RESOLVED ||
        new_status == SosStatus::CANCEL_REQUESTED) {
        // Do not regress CANCEL_REQUESTED back to RECEIVED/ACKNOWLEDGED; only RESOLVED closes it
        if (status_ == SosStatus::CANCEL_REQUESTED && new_status != SosStatus::RESOLVED) {
            operator_by_   = by;
            operator_note_ = note;
            operator_at_   = at_iso;
            return true;
        }
        status_        = new_status;
        operator_by_   = by;
        operator_note_ = note;
        operator_at_   = at_iso;
        return true;
    }
    return false;
}

bool SosStateMachine::clearIfResolved() {
    if (status_ == SosStatus::RESOLVED) {
        reset();
        return true;
    }
    return false;
}

uint32_t SosStateMachine::holdProgressMs(uint64_t now_ms) const {
    if (status_ != SosStatus::ARMING || now_ms <= state_started_ms_) return 0;
    const uint64_t d = now_ms - state_started_ms_;
    return (d >= kHoldToArmMs) ? kHoldToArmMs : static_cast<uint32_t>(d);
}

uint32_t SosStateMachine::countdownRemainingMs(uint64_t now_ms) const {
    if (status_ != SosStatus::COUNTDOWN) return 0;
    if (now_ms >= state_started_ms_ + kCountdownMs) return 0;
    return static_cast<uint32_t>((state_started_ms_ + kCountdownMs) - now_ms);
}

}  // namespace hw2
