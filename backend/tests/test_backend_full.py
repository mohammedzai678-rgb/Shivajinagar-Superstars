"""Comprehensive unit and integration test suite for the HW-2 Backend, Alert Engine,
Baseline Learning Engine, RBAC, SOS Lifecycle, Offline Sync, Reports, and WebSockets.
"""
from __future__ import annotations

import json
import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.alerts.generate_vectors import verify_cases
from backend.app.config import reset_settings_cache
from backend.app.database.session import configure_database, get_session_factory, init_db
from backend.app.main import create_app
from backend.app.models.entities import Device, SensorReading, iso_utc, utcnow
from backend.app.services.auth import clear_login_rate_limiter, hash_password
from backend.app.models.entities import Astronaut, User
from backend.app.services.ingestion import check_offline_devices


@pytest.fixture()
def test_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "hw2_test.db"
    monkeypatch.setenv("HW2_ENV", "test")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("JWT_SECRET", secrets.token_urlsafe(48))
    monkeypatch.setenv("MQTT_ENABLED", "false")
    monkeypatch.setenv("BASELINE_MIN_REST_PROVISIONAL", "4")
    monkeypatch.setenv("BASELINE_MIN_REST_ESTABLISHED", "8")
    monkeypatch.setenv("BASELINE_MIN_SESSIONS_ESTABLISHED", "2")
    monkeypatch.setenv("BASELINE_MIN_DAYS_ESTABLISHED", "2")

    reset_settings_cache()
    clear_login_rate_limiter()
    configure_database(f"sqlite:///{db_file.as_posix()}")
    init_db()

    # Seed roles + two astronauts (random passwords per run — never hardcoded credentials)
    passwords = {role: secrets.token_urlsafe(16) for role in ("admin", "operator", "medical", "ast1", "ast2")}
    sf = get_session_factory()
    db = sf()
    try:
        now = utcnow()
        db.add_all(
            [
                Astronaut(astronaut_id="AST-001", full_name="Cmdr. R. Chawla", mission="Lunar-1", share_ai_history=False, created_at=now, updated_at=now),
                Astronaut(astronaut_id="AST-002", full_name="Dr. M. Collins", mission="Lunar-1", share_ai_history=False, created_at=now, updated_at=now),
            ]
        )
        db.flush()
        db.add_all(
            [
                User(username="admin", password_hash=hash_password(passwords["admin"]), full_name="Admin", role="admin", is_active=True, created_at=now, updated_at=now),
                User(username="operator1", password_hash=hash_password(passwords["operator"]), full_name="Operator", role="operator", is_active=True, created_at=now, updated_at=now),
                User(username="med1", password_hash=hash_password(passwords["medical"]), full_name="Flight Surgeon", role="medical_officer", is_active=True, created_at=now, updated_at=now),
                User(username="ast1", password_hash=hash_password(passwords["ast1"]), full_name="Cmdr. R. Chawla", role="astronaut", astronaut_id="AST-001", is_active=True, created_at=now, updated_at=now),
                User(username="ast2", password_hash=hash_password(passwords["ast2"]), full_name="Dr. M. Collins", role="astronaut", astronaut_id="AST-002", is_active=True, created_at=now, updated_at=now),
            ]
        )
        db.commit()
    finally:
        db.close()

    app = create_app()
    with TestClient(app) as client:
        yield client, passwords


def _login(client: TestClient, username: str, password: str) -> dict:
    r = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    return r.json()


def _bearer(tokens: dict) -> dict[str, str]:
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def test_shared_alert_engine_vectors():
    vec_path = Path(__file__).resolve().parents[2] / "protocol" / "test_vectors" / "alert_engine_vectors.json"
    assert vec_path.exists(), "Shared alert_engine_vectors.json must exist"
    doc = json.loads(vec_path.read_text(encoding="utf-8"))
    assert len(doc["cases"]) >= 12
    verify_cases(doc["cases"])


def test_auth_refresh_logout_rate_limit_and_recovery(test_env):
    client, pw = test_env

    # Login + /auth/me + rotating refresh + logout revocation
    tok = _login(client, "ast1", pw["ast1"])
    me = client.get("/api/v1/auth/me", headers=_bearer(tok))
    assert me.status_code == 200 and me.json()["astronaut_id"] == "AST-001"

    ref = client.post("/api/v1/auth/refresh", json={"refresh_token": tok["refresh_token"]})
    assert ref.status_code == 200
    new_tok = ref.json()
    assert new_tok["refresh_token"] != tok["refresh_token"]

    # Reusing rotated refresh token fails
    reuse = client.post("/api/v1/auth/refresh", json={"refresh_token": tok["refresh_token"]})
    assert reuse.status_code == 401

    # Logout revokes session
    out = client.post("/api/v1/auth/logout", json={"refresh_token": new_tok["refresh_token"]}, headers=_bearer(new_tok))
    assert out.status_code == 204
    after_out = client.post("/api/v1/auth/refresh", json={"refresh_token": new_tok["refresh_token"]})
    assert after_out.status_code == 401

    # Admin issues recovery token and resets password
    admin_tok = _login(client, "admin", pw["admin"])
    users = client.get("/api/v1/users", headers=_bearer(admin_tok)).json()
    ast2_user = next(u for u in users if u["username"] == "ast2")
    rec = client.post("/api/v1/auth/recovery/issue", json={"user_id": ast2_user["id"]}, headers=_bearer(admin_tok))
    assert rec.status_code == 200
    new_pw = secrets.token_urlsafe(16)
    rst = client.post(
        "/api/v1/auth/recovery/reset",
        json={"username": "ast2", "reset_token": rec.json()["reset_token"], "new_password": new_pw},
    )
    assert rst.status_code == 204
    assert _login(client, "ast2", new_pw)["user"]["username"] == "ast2"

    # Login rate limit: 5 failures -> 429 on 6th attempt
    for _ in range(5):
        bad = client.post("/api/v1/auth/login", json={"username": "operator1", "password": "wrong-password-123"})
        assert bad.status_code == 401
    throttled = client.post("/api/v1/auth/login", json={"username": "operator1", "password": pw["operator"]})
    assert throttled.status_code == 429


def test_rbac_scoping_device_telemetry_dedup_watchdog_and_reports(test_env):
    client, pw = test_env
    admin_tok = _login(client, "admin", pw["admin"])
    op_tok = _login(client, "operator1", pw["operator"])
    ast1_tok = _login(client, "ast1", pw["ast1"])
    ast2_tok = _login(client, "ast2", pw["ast2"])

    # Astronaut cannot register devices or view other astronauts
    assert client.post("/api/v1/devices", json={"device_id": "HW2-24A16012AB3C"}, headers=_bearer(ast1_tok)).status_code == 403
    assert client.get("/api/v1/astronauts/AST-002", headers=_bearer(ast1_tok)).status_code == 403
    assert len(client.get("/api/v1/astronauts", headers=_bearer(ast1_tok)).json()) == 1
    assert len(client.get("/api/v1/astronauts", headers=_bearer(op_tok)).json()) == 2

    # Admin registers and assigns device to AST-001
    reg = client.post(
        "/api/v1/devices",
        json={"device_id": "HW2-24A16012AB3C", "label": "Watch Alpha"},
        headers=_bearer(admin_tok),
    )
    assert reg.status_code == 201
    dev_token = reg.json()["device_token"]
    dev_hdr = {"Authorization": f"Device HW2-24A16012AB3C:{dev_token}"}

    assign = client.post(
        "/api/v1/devices/HW2-24A16012AB3C/assign",
        json={"astronaut_id": "AST-001"},
        headers=_bearer(admin_tok),
    )
    assert assign.status_code == 200

    # Device sends session start + live telemetry (with a deliberately mismatched cached astronaut_id AST-002)
    t0 = datetime.now(timezone.utc).replace(microsecond=0)
    start_env = {
        "v": 1,
        "type": "session.event",
        "msg_id": "HW2-24A16012AB3C:boot0001:1",
        "seq": 1,
        "device_id": "HW2-24A16012AB3C",
        "astronaut_id": "AST-002",  # Mismatched! Server must override to AST-001 & audit
        "ts_utc": iso_utc(t0),
        "ts_ms": 1000,
        "time_src": "rtc",
        "source": "device",
        "payload": {
            "session_id": "SES-HW2-24A16012AB3C-20261210T060000Z",
            "action": "start",
            "at": iso_utc(t0),
            "sensors_ok": {"max30102": True, "max30205": True, "mpu6050": True},
        },
    }
    live_good = {
        "v": 1,
        "type": "vitals.live",
        "msg_id": "HW2-24A16012AB3C:boot0001:2",
        "seq": 2,
        "device_id": "HW2-24A16012AB3C",
        "astronaut_id": "AST-001",
        "ts_utc": iso_utc(t0 + timedelta(seconds=1)),
        "ts_ms": 2000,
        "time_src": "rtc",
        "source": "device",
        "payload": {
            "session_id": "SES-HW2-24A16012AB3C-20261210T060000Z",
            "hr": {"v": 66.0, "q": "GOOD", "state": "GREEN", "z": 0.2},
            "spo2": {"v": 97.5, "q": "GOOD", "state": "GREEN", "z": 0.0, "calibrated": False},
            "temp": {"v": 33.4, "q": "GOOD", "state": "GREEN", "z": -0.1, "site": "skin"},
            "motion": {"activity": "REST", "enmo_mg": 10.5, "gyro_dps": 1.2, "pitch": 1.0, "roll": 0.5, "impact": False, "still_s": 10},
            "overall": "GREEN",
            "battery": {"pct": 88, "mv": 4010, "charging": False, "valid": True},
            "rssi": -58,
            "acq_lat_ms": 9,
        },
    }
    live_unreliable = {
        "v": 1,
        "type": "vitals.live",
        "msg_id": "HW2-24A16012AB3C:boot0001:3",
        "seq": 3,
        "device_id": "HW2-24A16012AB3C",
        "astronaut_id": "AST-001",
        "ts_utc": iso_utc(t0 + timedelta(seconds=2)),
        "ts_ms": 3000,
        "time_src": "uptime",  # Must be flagged time_valid=False!
        "source": "device",
        "payload": {
            "session_id": "SES-HW2-24A16012AB3C-20261210T060000Z",
            "hr": {"v": 155.0, "q": "MOTION", "state": "UNRELIABLE", "z": None},
            "spo2": {"v": 82.0, "q": "MOTION", "state": "UNRELIABLE", "z": None, "calibrated": False},
            "temp": {"v": 33.4, "q": "GOOD", "state": "GREEN", "z": 0.0, "site": "skin"},
            "motion": {"activity": "VIGOROUS", "enmo_mg": 410.0, "gyro_dps": 88.0, "impact": False, "still_s": 0},
            "overall": "UNRELIABLE",
            "battery": {"pct": 88, "mv": 4010, "charging": False},
            "rssi": -59,
        },
    }

    ing = client.post("/api/v1/device/telemetry", json={"messages": [start_env, live_good, live_unreliable]}, headers=dev_hdr)
    assert ing.status_code == 200
    assert "HW2-24A16012AB3C:boot0001:1" in ing.json()["msg_ids"]

    # Re-sending start_env must be deduplicated and returned in duplicates ACK list
    dup = client.post("/api/v1/device/telemetry", json=start_env, headers=dev_hdr)
    assert dup.status_code == 200
    assert "HW2-24A16012AB3C:boot0001:1" in dup.json()["duplicates"]

    # Bucketed vitals MUST aggregate GOOD readings only (HR=66.0, excluding the 155.0 MOTION artefact!)
    vit = client.get(
        "/api/v1/astronauts/AST-001/vitals",
        params={"from": iso_utc(t0 - timedelta(minutes=1)), "to": iso_utc(t0 + timedelta(minutes=1)), "bucket": "1h", "include_simulated": "false"},
        headers=_bearer(ast1_tok),
    )
    assert vit.status_code == 200
    pts = vit.json()["points"]
    assert len(pts) == 1
    assert pts[0]["hr"] == pytest.approx(66.0)
    assert pts[0]["n"] == 2 and pts[0]["n_good"] == 1
    analysis = vit.json()["analysis"]
    assert analysis["simulated_excluded"] is True
    assert analysis["metrics"]["hr"]["n_good"] == 1
    assert analysis["metrics"]["hr"]["median"] == pytest.approx(66.0)

    # USB-only telemetry must not persist the monitor's invalid zero as a battery percentage.
    usb_only = json.loads(json.dumps(live_good))
    usb_only["msg_id"] = "HW2-24A16012AB3C:boot0001:4"
    usb_only["seq"] = 4
    usb_only["ts_utc"] = iso_utc(t0 + timedelta(seconds=3))
    usb_only["payload"]["battery"] = {"pct": 0, "mv": 0, "charging": False, "valid": False}
    usb_ing = client.post("/api/v1/device/telemetry", json=usb_only, headers=dev_hdr)
    assert usb_ing.status_code == 200
    devices = client.get("/api/v1/devices", headers=_bearer(admin_tok)).json()
    wearable = next(item for item in devices if item["device_id"] == "HW2-24A16012AB3C")
    assert wearable["battery_valid"] is False and wearable["battery_pct"] is None

    # Audit log recorded device_assignment_mismatch
    audits = client.get("/api/v1/audit-logs", params={"action": "device_assignment_mismatch"}, headers=_bearer(admin_tok))
    assert audits.status_code == 200 and len(audits.json()) >= 1

    # CSV & PDF exports succeed and forbid AST-002 from downloading AST-001's report
    assert client.get("/api/v1/reports/astronauts/AST-001/vitals.csv", headers=_bearer(ast2_tok)).status_code == 403
    csv_r = client.get("/api/v1/reports/astronauts/AST-001/vitals.csv", headers=_bearer(ast1_tok))
    assert csv_r.status_code == 200 and "spo2_calibrated" in csv_r.text
    pdf_r = client.get("/api/v1/reports/astronauts/AST-001/summary.pdf", headers=_bearer(op_tok))
    assert pdf_r.status_code == 200 and pdf_r.content.startswith(b"%PDF")

    # 90-second silence watchdog marks device offline and raises communication_lost system alert
    sf = get_session_factory()
    db = sf()
    try:
        stale_Ids = check_offline_devices(db, now=utcnow() + timedelta(seconds=120))
        assert "HW2-24A16012AB3C" in stale_Ids
    finally:
        db.close()

    alerts = client.get("/api/v1/alerts", params={"astronaut_id": "AST-001"}, headers=_bearer(op_tok)).json()
    assert any(a["rule"] == "communication_lost" for a in alerts)


def test_sos_lifecycle_cancel_requested_and_offline_sync(test_env):
    client, pw = test_env
    ast1_tok = _login(client, "ast1", pw["ast1"])
    op_tok = _login(client, "operator1", pw["operator"])

    sos_id = f"SOS-MOBILE-20261210T061000Z-{secrets.token_hex(2)}"
    create_r = client.post(
        "/api/v1/sos",
        json={"event_id": sos_id, "trigger": "mobile", "triggered_at": iso_utc(utcnow())},
        headers=_bearer(ast1_tok),
    )
    assert create_r.status_code in (200, 201)
    assert create_r.json()["status"] == "received"

    # Idempotent retry with same event_id returns same SOS record without duplicate crash
    retry_r = client.post(
        "/api/v1/sos",
        json={"event_id": sos_id, "trigger": "mobile"},
        headers=_bearer(ast1_tok),
    )
    assert retry_r.status_code in (200, 201)
    assert retry_r.json()["event_id"] == sos_id

    # Astronaut requests cancel AFTER transmission -> MUST NOT resolve!
    canc = client.post(f"/api/v1/sos/{sos_id}/cancel-request", json={"note": "Accidental bump"}, headers=_bearer(ast1_tok))
    assert canc.status_code == 200
    assert canc.json()["cancel_requested"] is True
    assert canc.json()["status"] != "resolved"

    # Astronaut cannot resolve their own SOS; operator must acknowledge/resolve with non-blank note
    assert client.post(f"/api/v1/sos/{sos_id}/resolve", json={"note": "try"}, headers=_bearer(ast1_tok)).status_code == 403
    assert client.post(f"/api/v1/sos/{sos_id}/resolve", json={"note": "   "}, headers=_bearer(op_tok)).status_code == 422

    ack = client.post(f"/api/v1/sos/{sos_id}/acknowledge", json={"note": "Copy, checking telemetry"}, headers=_bearer(op_tok))
    assert ack.status_code == 200 and ack.json()["status"] == "acknowledged"

    res = client.post(f"/api/v1/sos/{sos_id}/resolve", json={"note": "Confirmed accidental trigger via voice loop"}, headers=_bearer(op_tok))
    assert res.status_code == 200 and res.json()["status"] == "resolved"

    # Offline sync push & pull idempotency for reminders + events
    rem_id = str(uuid.uuid4())
    ev_id = str(uuid.uuid4())
    now_iso = iso_utc(utcnow())
    push1 = client.post(
        "/api/v1/sync/push",
        json={
            "reminders": [
                {
                    "reminder_id": rem_id,
                    "astronaut_id": "AST-001",
                    "title": "Check SpO2 Probe Strap",
                    "category": "health_check",
                    "due_at": now_iso,
                    "updated_at": now_iso,
                }
            ],
            "reminder_events": [{"event_id": ev_id, "reminder_id": rem_id, "action": "completed", "at": now_iso}],
            "sos_events": [],
        },
        headers=_bearer(ast1_tok),
    )
    assert push1.status_code == 200
    assert rem_id in push1.json()["accepted"] and ev_id in push1.json()["accepted"]

    # Second identical push reports duplicates cleanly
    push2 = client.post(
        "/api/v1/sync/push",
        json={
            "reminders": [{"reminder_id": rem_id, "astronaut_id": "AST-001", "title": "Check SpO2 Probe Strap", "due_at": now_iso, "updated_at": now_iso}],
            "reminder_events": [{"event_id": ev_id, "reminder_id": rem_id, "action": "completed", "at": now_iso}],
        },
        headers=_bearer(ast1_tok),
    )
    assert rem_id in push2.json()["duplicates"] and ev_id in push2.json()["duplicates"]

    changes = client.get("/api/v1/sync/changes", headers=_bearer(ast1_tok)).json()
    assert any(r["reminder_id"] == rem_id and r["status"] == "completed" for r in changes["reminders"])


def test_personal_baseline_learning_outlier_protection_and_medical_approval(test_env):
    client, pw = test_env
    admin_tok = _login(client, "admin", pw["admin"])
    med_tok = _login(client, "med1", pw["medical"])
    op_tok = _login(client, "operator1", pw["operator"])
    ast1_tok = _login(client, "ast1", pw["ast1"])

    reg = client.post("/api/v1/devices", json={"device_id": "HW2-AABBCCDDEEFF"}, headers=_bearer(admin_tok)).json()
    client.post("/api/v1/devices/HW2-AABBCCDDEEFF/assign", json={"astronaut_id": "AST-001"}, headers=_bearer(admin_tok))

    # Insert two clean 60-second resting epochs first, below the provisional threshold.
    sf = get_session_factory()
    db = sf()
    base_day1 = datetime(2026, 12, 8, 10, 0, 0, tzinfo=timezone.utc)
    try:
        rows = []
        for ep in range(2):
            for s in range(50):
                ts = base_day1 + timedelta(minutes=ep, seconds=s)
                rows.append(
                    SensorReading(
                        device_id="HW2-AABBCCDDEEFF",
                        astronaut_id="AST-001",
                        session_id="SES-DAY1",
                        ts_utc=ts,
                        hr_v=64.0 + (ep % 3) * 0.5,
                        hr_q="GOOD",
                        hr_state="GREEN",
                        spo2_v=97.5 + (s % 2) * 0.2,
                        spo2_q="GOOD",
                        spo2_state="GREEN",
                        temp_v=33.5,
                        temp_q="GOOD",
                        temp_state="GREEN",
                        activity="REST",
                        overall="GREEN",
                        source="device",
                        time_src="rtc",
                        time_valid=True,
                    )
                )
        db.add_all(rows)
        db.commit()
    finally:
        db.close()

    # The first two epochs create a continuously updated learning candidate, not an approved baseline.
    rec_learning = client.post("/api/v1/astronauts/AST-001/baseline/recompute", headers=_bearer(med_tok))
    assert rec_learning.status_code in (200, 201)
    b_learning = client.get("/api/v1/astronauts/AST-001/baseline", headers=_bearer(ast1_tok)).json()
    assert b_learning["status"] == "learning"
    assert b_learning["current"] is None and b_learning["candidate"]["review_status"] == "pending_review"

    # Add three more resting epochs; reaching the threshold auto-approves and clears the stale candidate pointer.
    db = sf()
    try:
        rows = []
        for ep in range(2, 5):
            for s in range(50):
                ts = base_day1 + timedelta(minutes=ep, seconds=s)
                rows.append(
                    SensorReading(
                        device_id="HW2-AABBCCDDEEFF",
                        astronaut_id="AST-001",
                        session_id="SES-DAY1",
                        ts_utc=ts,
                        hr_v=64.0 + (ep % 3) * 0.5,
                        hr_q="GOOD",
                        hr_state="GREEN",
                        spo2_v=97.5 + (s % 2) * 0.2,
                        spo2_q="GOOD",
                        spo2_state="GREEN",
                        temp_v=33.5,
                        temp_q="GOOD",
                        temp_state="GREEN",
                        activity="REST",
                        overall="GREEN",
                        source="device",
                        time_src="rtc",
                        time_valid=True,
                    )
                )
        db.add_all(rows)
        db.commit()
    finally:
        db.close()

    # First provisional baseline is auto-approved once the qualified rest threshold is met.
    rec1 = client.post("/api/v1/astronauts/AST-001/baseline/recompute", headers=_bearer(med_tok))
    assert rec1.status_code in (200, 201)
    b1 = client.get("/api/v1/astronauts/AST-001/baseline", headers=_bearer(ast1_tok)).json()
    assert b1["status"] == "provisional"
    assert b1["current"]["review_status"] == "approved" and b1["candidate"] is None
    assert b1["current"]["metrics"]["hr"]["rest"]["center"] == pytest.approx(64.5, abs=1.0)

    # Insert Day 2 epochs: 5 normal resting epochs (~65 bpm) + 3 extreme abnormal outlier epochs (165 bpm!)
    base_day2 = datetime(2026, 12, 9, 10, 0, 0, tzinfo=timezone.utc)
    db = sf()
    try:
        rows = []
        for ep in range(8):
            hr_val = 165.0 if ep >= 5 else (65.0 + (ep % 2) * 0.4)
            for s in range(50):
                ts = base_day2 + timedelta(minutes=ep, seconds=s)
                rows.append(
                    SensorReading(
                        device_id="HW2-AABBCCDDEEFF",
                        astronaut_id="AST-001",
                        session_id="SES-DAY2",
                        ts_utc=ts,
                        hr_v=hr_val,
                        hr_q="GOOD",
                        hr_state="GREEN",
                        spo2_v=97.6,
                        spo2_q="GOOD",
                        spo2_state="GREEN",
                        temp_v=33.5,
                        temp_q="GOOD",
                        temp_state="GREEN",
                        activity="REST",
                        overall="GREEN",
                        source="device",
                        time_src="rtc",
                        time_valid=True,
                    )
                )
        db.add_all(rows)
        db.commit()
    finally:
        db.close()

    # Recompute: modified z-score (>3.5) MUST exclude the 165 bpm epochs, and status transition provisional->established requires medical_officer approval!
    rec2 = client.post("/api/v1/astronauts/AST-001/baseline/recompute", headers=_bearer(med_tok))
    assert rec2.status_code in (200, 201)
    b2 = client.get("/api/v1/astronauts/AST-001/baseline", headers=_bearer(ast1_tok)).json()
    cand = b2["candidate"]
    assert cand is not None and cand["status"] == "established"
    # Outlier epochs were rejected, so center remains ~64.7 bpm (Nowhere near 165!)
    assert cand["metrics"]["hr"]["rest"]["center"] < 67.0

    # Operator cannot approve baseline version; Medical Officer can
    assert (
        client.post(
            f"/api/v1/baseline-versions/{cand['id']}/review",
            json={"decision": "approve", "note": "op try"},
            headers=_bearer(op_tok),
        ).status_code
        == 403
    )
    rev = client.post(
        f"/api/v1/baseline-versions/{cand['id']}/review",
        json={"decision": "approve", "note": "Approved after Day 2 rest verification"},
        headers=_bearer(med_tok),
    )
    assert rev.status_code == 200
    b_final = client.get("/api/v1/astronauts/AST-001/baseline", headers=_bearer(ast1_tok)).json()
    assert b_final["current"]["id"] == cand["id"]
    assert b_final["status"] == "established"


def test_ai_privacy_gate_and_websocket_stream(test_env):
    client, pw = test_env
    ast1_tok = _login(client, "ast1", pw["ast1"])
    op_tok = _login(client, "operator1", pw["operator"])
    admin_tok = _login(client, "admin", pw["admin"])

    # Ask deterministic personal sensor question
    ans = client.post("/api/v1/assistant/ask", json={"question": "Do I have any pending reminders?"}, headers=_bearer(ast1_tok))
    assert ans.status_code == 200
    assert ans.json()["intent"] == "reminders"

    # Operator & Admin CANNOT view AST-001 AI history while share_ai_history=False
    assert client.get("/api/v1/assistant/history", params={"astronaut_id": "AST-001"}, headers=_bearer(op_tok)).status_code == 403
    assert client.get("/api/v1/assistant/history", params={"astronaut_id": "AST-001"}, headers=_bearer(admin_tok)).status_code == 403
    assert len(client.get("/api/v1/assistant/history", headers=_bearer(ast1_tok)).json()) == 1

    # Astronaut opts in -> Operator can now view
    opt_in = client.patch("/api/v1/astronauts/AST-001", json={"share_ai_history": True}, headers=_bearer(ast1_tok))
    assert opt_in.status_code == 200
    assert client.get("/api/v1/assistant/history", params={"astronaut_id": "AST-001"}, headers=_bearer(op_tok)).status_code == 200

    # WebSocket connection & ping/pong
    with client.websocket_connect(f"/api/v1/ws?token={ast1_tok['access_token']}") as ws:
        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}
