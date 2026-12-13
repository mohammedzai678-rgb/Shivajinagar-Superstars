#pragma once

#include <cstdint>
#include <cstring>
#include <optional>
#include <string>

namespace hw2 {

// ============================================================================
// Normative Enumerations — protocol/PROTOCOL.md §5
// ============================================================================

enum class Quality : uint8_t {
    GOOD = 0,
    WARMUP,
    NO_CONTACT,
    LOW_PERFUSION,
    MOTION,
    IRREGULAR,
    SATURATED,
    DISCONNECTED,
    STALE,
    INVALID
};

enum class AlertLevel : uint8_t {
    GREEN = 0,
    AMBER = 1,
    RED = 2,
    UNRELIABLE = 3
};

enum class Activity : uint8_t {
    REST = 0,
    LIGHT,
    MODERATE,
    VIGOROUS,
    UNKNOWN
};

enum class SensorHealth : uint8_t {
    OK = 0,
    MISSING,
    ERROR,
    UNAVAILABLE
};

enum class SosStatus : uint8_t {
    NONE = 0,          // Idle (local state, no active SOS)
    ARMING,            // Local: press-and-hold 0..3s
    COUNTDOWN,         // Local: 5s pre-transmit cancel window
    ACTIVE,            // Wire: "active"
    RECEIVED,          // Wire: "received"
    ACKNOWLEDGED,      // Wire: "acknowledged"
    RESOLVED,          // Wire: "resolved"
    CANCEL_REQUESTED   // Wire: "cancel_requested"
};

enum class SosTrigger : uint8_t {
    BUTTON = 0,
    TOUCH,
    MOBILE,
    DASHBOARD,
    AUTO_FALL
};

enum class ReminderCategory : uint8_t {
    MEDICATION = 0,
    HYDRATION,
    EXERCISE,
    HEALTH_CHECK,
    SLEEP,
    MISSION_TASK,
    CUSTOM
};

enum class ReminderStatus : uint8_t {
    SCHEDULED = 0,
    DUE,
    SNOOZED,
    COMPLETED,
    DISMISSED,
    CANCELLED
};

enum class ReminderAction : uint8_t {
    CREATED = 0,
    UPDATED,
    FIRED,
    DISMISSED,
    SNOOZED,
    COMPLETED,
    CANCELLED
};

enum class ReminderRepeat : uint8_t {
    NONE = 0,
    DAILY,
    INTERVAL
};

enum class TimeSource : uint8_t {
    NTP = 0,
    RTC,
    RTC_UNSYNCED,
    UPTIME
};

enum class MetricId : uint8_t {
    HR = 0,
    SPO2 = 1,
    TEMP = 2,
    MOTION = 3,
    SYSTEM = 4
};

enum class AlertKind : uint8_t {
    RAISED = 0,
    ESCALATED,
    DEESCALATED,
    RESOLVED
};

// ============================================================================
// String Conversions (exact wire strings per PROTOCOL.md §5 & §6)
// ============================================================================

inline const char* toString(Quality q) {
    switch (q) {
        case Quality::GOOD:          return "GOOD";
        case Quality::WARMUP:        return "WARMUP";
        case Quality::NO_CONTACT:    return "NO_CONTACT";
        case Quality::LOW_PERFUSION: return "LOW_PERFUSION";
        case Quality::MOTION:        return "MOTION";
        case Quality::IRREGULAR:     return "IRREGULAR";
        case Quality::SATURATED:     return "SATURATED";
        case Quality::DISCONNECTED:  return "DISCONNECTED";
        case Quality::STALE:         return "STALE";
        case Quality::INVALID:       return "INVALID";
    }
    return "INVALID";
}

inline Quality parseQuality(const char* s) {
    if (!s) return Quality::INVALID;
    if (std::strcmp(s, "GOOD") == 0)          return Quality::GOOD;
    if (std::strcmp(s, "WARMUP") == 0)        return Quality::WARMUP;
    if (std::strcmp(s, "NO_CONTACT") == 0)    return Quality::NO_CONTACT;
    if (std::strcmp(s, "LOW_PERFUSION") == 0) return Quality::LOW_PERFUSION;
    if (std::strcmp(s, "MOTION") == 0)        return Quality::MOTION;
    if (std::strcmp(s, "IRREGULAR") == 0)     return Quality::IRREGULAR;
    if (std::strcmp(s, "SATURATED") == 0)     return Quality::SATURATED;
    if (std::strcmp(s, "DISCONNECTED") == 0)  return Quality::DISCONNECTED;
    if (std::strcmp(s, "STALE") == 0)         return Quality::STALE;
    return Quality::INVALID;
}

inline const char* toString(AlertLevel lvl) {
    switch (lvl) {
        case AlertLevel::GREEN:      return "GREEN";
        case AlertLevel::AMBER:      return "AMBER";
        case AlertLevel::RED:        return "RED";
        case AlertLevel::UNRELIABLE: return "UNRELIABLE";
    }
    return "UNRELIABLE";
}

inline AlertLevel parseAlertLevel(const char* s) {
    if (!s) return AlertLevel::UNRELIABLE;
    if (std::strcmp(s, "GREEN") == 0) return AlertLevel::GREEN;
    if (std::strcmp(s, "AMBER") == 0) return AlertLevel::AMBER;
    if (std::strcmp(s, "RED") == 0)   return AlertLevel::RED;
    return AlertLevel::UNRELIABLE;
}

inline const char* toString(Activity a) {
    switch (a) {
        case Activity::REST:     return "REST";
        case Activity::LIGHT:    return "LIGHT";
        case Activity::MODERATE: return "MODERATE";
        case Activity::VIGOROUS: return "VIGOROUS";
        case Activity::UNKNOWN:  return "UNKNOWN";
    }
    return "UNKNOWN";
}

inline Activity parseActivity(const char* s) {
    if (!s) return Activity::UNKNOWN;
    if (std::strcmp(s, "REST") == 0)     return Activity::REST;
    if (std::strcmp(s, "LIGHT") == 0)    return Activity::LIGHT;
    if (std::strcmp(s, "MODERATE") == 0) return Activity::MODERATE;
    if (std::strcmp(s, "VIGOROUS") == 0) return Activity::VIGOROUS;
    return Activity::UNKNOWN;
}

inline const char* activityBaselineGroup(Activity a) {
    switch (a) {
        case Activity::REST:     return "rest";
        case Activity::LIGHT:    return "light";
        case Activity::MODERATE:
        case Activity::VIGOROUS: return "active";
        case Activity::UNKNOWN:  return "rest";
    }
    return "rest";
}

inline const char* toString(SensorHealth sh) {
    switch (sh) {
        case SensorHealth::OK:       return "OK";
        case SensorHealth::MISSING:  return "MISSING";
        case SensorHealth::ERROR:    return "ERROR";
        case SensorHealth::UNAVAILABLE: return "DISABLED";
    }
    return "ERROR";
}

inline const char* toString(SosStatus st) {
    switch (st) {
        case SosStatus::NONE:             return "none";
        case SosStatus::ARMING:           return "arming";
        case SosStatus::COUNTDOWN:        return "countdown";
        case SosStatus::ACTIVE:           return "active";
        case SosStatus::RECEIVED:         return "received";
        case SosStatus::ACKNOWLEDGED:     return "acknowledged";
        case SosStatus::RESOLVED:         return "resolved";
        case SosStatus::CANCEL_REQUESTED: return "cancel_requested";
    }
    return "none";
}

inline SosStatus parseSosStatus(const char* s) {
    if (!s) return SosStatus::NONE;
    if (std::strcmp(s, "active") == 0)           return SosStatus::ACTIVE;
    if (std::strcmp(s, "received") == 0)         return SosStatus::RECEIVED;
    if (std::strcmp(s, "acknowledged") == 0)     return SosStatus::ACKNOWLEDGED;
    if (std::strcmp(s, "resolved") == 0)         return SosStatus::RESOLVED;
    if (std::strcmp(s, "cancel_requested") == 0) return SosStatus::CANCEL_REQUESTED;
    return SosStatus::NONE;
}

inline const char* toString(SosTrigger tr) {
    switch (tr) {
        case SosTrigger::BUTTON:    return "button";
        case SosTrigger::TOUCH:     return "touch";
        case SosTrigger::MOBILE:    return "mobile";
        case SosTrigger::DASHBOARD: return "dashboard";
        case SosTrigger::AUTO_FALL: return "auto_fall";
    }
    return "button";
}

inline const char* toString(ReminderCategory c) {
    switch (c) {
        case ReminderCategory::MEDICATION:   return "medication";
        case ReminderCategory::HYDRATION:    return "hydration";
        case ReminderCategory::EXERCISE:     return "exercise";
        case ReminderCategory::HEALTH_CHECK: return "health_check";
        case ReminderCategory::SLEEP:        return "sleep";
        case ReminderCategory::MISSION_TASK: return "mission_task";
        case ReminderCategory::CUSTOM:       return "custom";
    }
    return "custom";
}

inline ReminderCategory parseReminderCategory(const char* s) {
    if (!s) return ReminderCategory::CUSTOM;
    if (std::strcmp(s, "medication") == 0)   return ReminderCategory::MEDICATION;
    if (std::strcmp(s, "hydration") == 0)    return ReminderCategory::HYDRATION;
    if (std::strcmp(s, "exercise") == 0)     return ReminderCategory::EXERCISE;
    if (std::strcmp(s, "health_check") == 0) return ReminderCategory::HEALTH_CHECK;
    if (std::strcmp(s, "sleep") == 0)        return ReminderCategory::SLEEP;
    if (std::strcmp(s, "mission_task") == 0) return ReminderCategory::MISSION_TASK;
    return ReminderCategory::CUSTOM;
}

inline const char* toString(ReminderStatus st) {
    switch (st) {
        case ReminderStatus::SCHEDULED: return "scheduled";
        case ReminderStatus::DUE:       return "due";
        case ReminderStatus::SNOOZED:   return "snoozed";
        case ReminderStatus::COMPLETED: return "completed";
        case ReminderStatus::DISMISSED: return "dismissed";
        case ReminderStatus::CANCELLED: return "cancelled";
    }
    return "scheduled";
}

inline ReminderStatus parseReminderStatus(const char* s) {
    if (!s) return ReminderStatus::SCHEDULED;
    if (std::strcmp(s, "scheduled") == 0) return ReminderStatus::SCHEDULED;
    if (std::strcmp(s, "due") == 0)       return ReminderStatus::DUE;
    if (std::strcmp(s, "snoozed") == 0)   return ReminderStatus::SNOOZED;
    if (std::strcmp(s, "completed") == 0) return ReminderStatus::COMPLETED;
    if (std::strcmp(s, "dismissed") == 0) return ReminderStatus::DISMISSED;
    if (std::strcmp(s, "cancelled") == 0) return ReminderStatus::CANCELLED;
    return ReminderStatus::SCHEDULED;
}

inline const char* toString(ReminderAction a) {
    switch (a) {
        case ReminderAction::CREATED:   return "created";
        case ReminderAction::UPDATED:   return "updated";
        case ReminderAction::FIRED:     return "fired";
        case ReminderAction::DISMISSED: return "dismissed";
        case ReminderAction::SNOOZED:   return "snoozed";
        case ReminderAction::COMPLETED: return "completed";
        case ReminderAction::CANCELLED: return "cancelled";
    }
    return "updated";
}

inline const char* toString(ReminderRepeat r) {
    switch (r) {
        case ReminderRepeat::NONE:     return "none";
        case ReminderRepeat::DAILY:    return "daily";
        case ReminderRepeat::INTERVAL: return "interval";
    }
    return "none";
}

inline ReminderRepeat parseReminderRepeat(const char* s) {
    if (!s) return ReminderRepeat::NONE;
    if (std::strcmp(s, "daily") == 0)    return ReminderRepeat::DAILY;
    if (std::strcmp(s, "interval") == 0) return ReminderRepeat::INTERVAL;
    return ReminderRepeat::NONE;
}

inline const char* toString(TimeSource ts) {
    switch (ts) {
        case TimeSource::NTP:          return "ntp";
        case TimeSource::RTC:          return "rtc";
        case TimeSource::RTC_UNSYNCED: return "rtc_unsynced";
        case TimeSource::UPTIME:       return "uptime";
    }
    return "uptime";
}

inline const char* toString(MetricId m) {
    switch (m) {
        case MetricId::HR:     return "hr";
        case MetricId::SPO2:   return "spo2";
        case MetricId::TEMP:   return "temp";
        case MetricId::MOTION: return "motion";
        case MetricId::SYSTEM: return "system";
    }
    return "system";
}

inline const char* toString(AlertKind k) {
    switch (k) {
        case AlertKind::RAISED:      return "raised";
        case AlertKind::ESCALATED:   return "escalated";
        case AlertKind::DEESCALATED: return "deescalated";
        case AlertKind::RESOLVED:    return "resolved";
    }
    return "raised";
}

}  // namespace hw2
