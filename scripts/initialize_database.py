"""Initialize HW-2 database schema and optionally bootstrap admin / demo accounts.

Security policy:
- Never hardcodes passwords or tokens.
- ``--create-admin`` reads ``INITIAL_ADMIN_PASSWORD`` from environment or prompts via ``getpass``.
- ``--demo`` creates demonstration crew, operator, medical_officer, and admin accounts with
  cryptographically random passwords printed ONCE to stdout, plus a registered demo wearable.
"""
from __future__ import annotations

import argparse
import getpass
import secrets
import sys
import uuid
from datetime import timedelta
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from sqlalchemy import select

from backend.app.config import get_settings
from backend.app.database.session import get_session_factory, init_db
from backend.app.models.entities import Astronaut, Device, Reminder, User, utcnow
from backend.app.services.audit import record_audit
from backend.app.services.auth import generate_device_token, hash_password


def _random_password() -> str:
    # >= 16 chars URL-safe random password satisfying >=8 char policy
    return secrets.token_urlsafe(14)


def ensure_admin(username: str, password: str | None) -> tuple[str, str | None]:
    init_db()
    session_factory = get_session_factory()
    db = session_factory()
    try:
        existing = db.scalar(select(User).where(User.username == username))
        if existing is not None:
            return username, None

        pw = (password or "").strip()
        generated = False
        if not pw:
            if sys.stdin.isatty():
                pw = getpass.getpass(f"Enter initial password for admin '{username}' (>=8 chars): ").strip()
            if not pw:
                pw = _random_password()
                generated = True

        now = utcnow()
        user = User(
            username=username,
            password_hash=hash_password(pw),
            full_name="Mission System Administrator",
            role="admin",
            is_active=True,
            created_at=now,
            updated_at=now,
        )
        db.add(user)
        record_audit(
            db,
            actor="cli:initialize_database",
            actor_role="system",
            action="bootstrap_admin_created",
            target_type="user",
            target_id=username,
        )
        db.commit()
        return username, (pw if generated else "(set from env/prompt)")
    finally:
        db.close()


def seed_demo() -> dict[str, dict[str, str]]:
    init_db()
    session_factory = get_session_factory()
    db = session_factory()
    issued_users: dict[str, str] = {}
    issued_devices: dict[str, str] = {}
    now = utcnow()
    try:
        astronaut_specs = [
            ("AST-001", "Cmdr. R. Chawla", "HORIZON-1", "Artemis Lunar Habitat Alpha"),
            ("AST-002", "Dr. M. Collins", "HORIZON-2", "Artemis Lunar Habitat Alpha"),
        ]
        for ast_id, full_name, call_sign, mission in astronaut_specs:
            if db.get(Astronaut, ast_id) is None:
                db.add(
                    Astronaut(
                        astronaut_id=ast_id,
                        full_name=full_name,
                        call_sign=call_sign,
                        mission=mission,
                        tz_offset_min=get_settings().TZ_OFFSET_MIN,
                        share_ai_history=False,
                        created_at=now,
                        updated_at=now,
                    )
                )
        db.flush()

        user_specs = [
            ("admin", "Mission Administrator", "admin", None),
            ("operator1", "Flight Controllers Desk", "operator", None),
            ("medofficer1", "Chief Flight Surgeon", "medical_officer", None),
            ("astronaut1", "Cmdr. R. Chawla", "astronaut", "AST-001"),
            ("astronaut2", "Dr. M. Collins", "astronaut", "AST-002"),
        ]
        for uname, fname, role, ast_id in user_specs:
            if db.scalar(select(User).where(User.username == uname)) is None:
                pw = _random_password()
                db.add(
                    User(
                        username=uname,
                        password_hash=hash_password(pw),
                        full_name=fname,
                        role=role,
                        astronaut_id=ast_id,
                        is_active=True,
                        created_at=now,
                        updated_at=now,
                    )
                )
                issued_users[f"{uname} ({role})"] = pw

        demo_devices = [
            ("HW2-24A16012AB3C", "Horizon Watch Alpha", "AST-001"),
            ("HW2-24A16012AB4D", "Horizon Watch Bravo", "AST-002"),
        ]
        for dev_id, label, ast_id in demo_devices:
            if db.get(Device, dev_id) is None:
                raw_tok, tok_hash = generate_device_token()
                db.add(
                    Device(
                        device_id=dev_id,
                        label=label,
                        token_hash=tok_hash,
                        astronaut_id=ast_id,
                        online=False,
                        monitoring=False,
                        created_at=now,
                        updated_at=now,
                    )
                )
                issued_devices[f"{dev_id} -> {ast_id}"] = raw_tok

        # Seed initial schedule reminders if none exist for AST-001
        existing_rem = db.scalar(select(Reminder).where(Reminder.astronaut_id == "AST-001").limit(1))
        if existing_rem is None:
            db.add_all(
                [
                    Reminder(
                        reminder_id=str(uuid.uuid4()),
                        astronaut_id="AST-001",
                        title="Electrolyte Hydration — 350 mL",
                        category="hydration",
                        due_at=now + timedelta(minutes=30),
                        status="scheduled",
                        repeat="interval",
                        repeat_interval_min=180,
                        notes="Standard lunar habitat hydration countermeasure.",
                        created_by="medofficer1",
                        created_at=now,
                        updated_at=now,
                    ),
                    Reminder(
                        reminder_id=str(uuid.uuid4()),
                        astronaut_id="AST-001",
                        title="ARED Resistive Exercise Protocol (45 min)",
                        category="exercise",
                        due_at=now + timedelta(hours=2),
                        status="scheduled",
                        repeat="daily",
                        repeat_interval_min=0,
                        notes="Monitor HR recovery curve post-session.",
                        created_by="medofficer1",
                        created_at=now,
                        updated_at=now,
                    ),
                ]
            )

        record_audit(
            db,
            actor="cli:initialize_database",
            actor_role="system",
            action="demo_environment_seeded",
            target_type="system",
            target_id="demo",
        )
        db.commit()
        return {"users": issued_users, "devices": issued_devices}
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Initialize HW-2 database tables and accounts.")
    parser.add_argument("--create-admin", action="store_true", help="Create initial admin user")
    parser.add_argument("--demo", action="store_true", help="Seed demo crew, roles, and wearable tokens")
    args = parser.parse_args()

    settings = get_settings()
    init_db()
    print(f"Database schema initialized at: {settings.effective_database_url}")

    if args.create_admin:
        uname, pw_info = ensure_admin(settings.INITIAL_ADMIN_USERNAME, settings.INITIAL_ADMIN_PASSWORD)
        if pw_info is None:
            print(f"Admin account '{uname}' already exists.")
        else:
            print(f"Admin account '{uname}' created. Password: {pw_info}")

    if args.demo:
        seeded = seed_demo()
        print("\n" + "=" * 72)
        print("HW-2 DEMO ACCOUNTS & WEARABLE TOKENS (SAVE NOW — RANDOMIZED, SHOWN ONCE)")
        print("=" * 72)
        if seeded["users"]:
            print("Users:")
            for label, pw in seeded["users"].items():
                print(f"  {label:<32} password: {pw}")
        else:
            print("Users: (demo users already existed; passwords unchanged)")

        if seeded["devices"]:
            print("\nDevices:")
            for label, tok in seeded["devices"].items():
                print(f"  {label:<32} token   : {tok}")
        else:
            print("\nDevices: (demo devices already existed; use scripts/provision_device.py --rotate for new tokens)")
        print("=" * 72)


if __name__ == "__main__":
    main()
