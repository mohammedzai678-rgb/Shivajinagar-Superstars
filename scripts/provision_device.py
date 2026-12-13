"""Provision or rotate a wearable device token in HW-2 and optionally update Mosquitto passwd.

Examples:
    python scripts/provision_device.py --device-id HW2-24A16012AB3C --astronaut-id AST-001 --write-mosquitto
    python scripts/provision_device.py --device-id HW2-24A16012AB3C --rotate --write-mosquitto

Never hardcodes secrets; outputs the generated plaintext device token ONCE to stdout.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import os
import re
import secrets
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from sqlalchemy import select

from backend.app.config import get_settings
from backend.app.database.session import get_session_factory, init_db
from backend.app.models.entities import Astronaut, Device, utcnow
from backend.app.services.audit import record_audit
from backend.app.services.auth import generate_device_token

DEVICE_ID_RE = re.compile(r"^HW2-[0-9A-FA-f]{12}$")


def mosquitto_pbkdf2_hash(password: str, iterations: int = 101) -> str:
    """Create Eclipse Mosquitto 2.x compatible ``$7$`` PBKDF2-SHA512 password hash."""
    salt = os.urandom(12)
    dk = hashlib.pbkdf2_hmac("sha512", password.encode("utf-8"), salt, iterations)
    salt_b64 = base64.b64encode(salt).decode("ascii")
    dk_b64 = base64.b64encode(dk).decode("ascii")
    return f"$7${iterations}${salt_b64}${dk_b64}"


def upsert_mosquitto_passwd(passwd_path: Path, username: str, password: str) -> None:
    passwd_path.parent.mkdir(parents=True, exist_ok=True)
    hashed = mosquitto_pbkdf2_hash(password)
    lines: list[str] = []
    if passwd_path.exists():
        lines = [
            ln
            for ln in passwd_path.read_text(encoding="utf-8").splitlines()
            if ln.strip() and not ln.startswith(f"{username}:")
        ]
    lines.append(f"{username}:{hashed}")
    passwd_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def provision_or_rotate(
    device_id: str,
    label: str | None = None,
    astronaut_id: str | None = None,
    rotate: bool = False,
    write_mosquitto: bool = False,
) -> tuple[str, str]:
    dev_id = device_id.strip().upper()
    if not DEVICE_ID_RE.match(dev_id):
        raise ValueError(f"Invalid device_id '{dev_id}'; expected HW2-<12 hex chars>.")

    init_db()
    session_factory = get_session_factory()
    db = session_factory()
    try:
        if astronaut_id:
            if db.get(Astronaut, astronaut_id) is None:
                raise ValueError(f"Astronaut '{astronaut_id}' does not exist in database.")
            for prev in db.scalars(
                select(Device).where(Device.astronaut_id == astronaut_id, Device.device_id != dev_id)
            ).all():
                prev.astronaut_id = None
                prev.updated_at = utcnow()

        raw_token, token_hash = generate_device_token()
        now = utcnow()
        device = db.get(Device, dev_id)
        if device is None:
            device = Device(
                device_id=dev_id,
                label=label or f"Wearable {dev_id[-4:]}",
                token_hash=token_hash,
                astronaut_id=astronaut_id,
                online=False,
                monitoring=False,
                created_at=now,
                updated_at=now,
            )
            db.add(device)
            action = "device_provisioned_cli"
        else:
            if not rotate:
                raise ValueError(
                    f"Device '{dev_id}' already exists. Pass --rotate to issue a replacement token."
                )
            device.token_hash = token_hash
            if label is not None:
                device.label = label
            if astronaut_id is not None:
                device.astronaut_id = astronaut_id
            device.updated_at = now
            action = "device_rotated_cli"

        record_audit(
            db,
            actor="cli:provision_device",
            actor_role="admin",
            action=action,
            target_type="device",
            target_id=dev_id,
            details={"astronaut_id": device.astronaut_id, "write_mosquitto": write_mosquitto},
        )
        db.commit()

        if write_mosquitto:
            settings = get_settings()
            passwd_file = Path(settings.MOSQUITTO_PASSWD_FILE)
            upsert_mosquitto_passwd(passwd_file, dev_id, raw_token)
            if settings.MQTT_SERVICE_USERNAME and settings.MQTT_SERVICE_PASSWORD:
                upsert_mosquitto_passwd(
                    passwd_file, settings.MQTT_SERVICE_USERNAME, settings.MQTT_SERVICE_PASSWORD
                )

        return dev_id, raw_token
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Register or rotate an HW-2 wearable device token.")
    parser.add_argument(
        "--device-id",
        default=f"HW2-{secrets.token_hex(6).upper()}",
        help="Device ID (HW2-<12HEX>); defaults to a randomly generated MAC-formatted ID.",
    )
    parser.add_argument("--label", default=None, help="Human-readable label for the wearable")
    parser.add_argument("--astronaut-id", default=None, help="Optional astronaut ID to assign (e.g., AST-001)")
    parser.add_argument("--rotate", action="store_true", help="Rotate token if device already exists")
    parser.add_argument(
        "--write-mosquitto",
        action="store_true",
        help="Write PBKDF2-SHA512 entry into MOSQUITTO_PASSWD_FILE",
    )
    args = parser.parse_args()

    dev_id, token = provision_or_rotate(
        device_id=args.device_id,
        label=args.label,
        astronaut_id=args.astronaut_id,
        rotate=args.rotate,
        write_mosquitto=args.write_mosquitto,
    )
    print("=" * 68)
    print("HW-2 WEARABLE PROVISIONED (SAVE TOKEN NOW — SHOWN ONCE ONLY)")
    print("=" * 68)
    print(f"Device ID      : {dev_id}")
    print(f"Astronaut ID   : {args.astronaut_id or '(unassigned)'}")
    print(f"Device Token   : {token}")
    print(f"HTTP Header    : Authorization: Device {dev_id}:{token}")
    print(f"Watch Serial   : prov token {token}")
    print("=" * 68)


if __name__ == "__main__":
    main()
