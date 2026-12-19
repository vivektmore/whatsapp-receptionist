"""Live HTTP smoke check against a running Swanvik WhatsApp Receptionist instance."""

from __future__ import annotations

import os
import sys

import httpx


def _require(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def main() -> int:
    base_url = (
        sys.argv[1] if len(sys.argv) > 1 else os.environ.get("APP_URL", "http://127.0.0.1:8000")
    ).rstrip("/")
    api_key = os.environ.get("ADMIN_API_KEY", "wrc_local_development_key_not_secret")

    with httpx.Client(timeout=60.0) as client:
        r = client.get(f"{base_url}/health")
        r.raise_for_status()
        _require(r.json()["status"] == "ok", f"Unexpected health payload: {r.text}")

        r = client.post(
            f"{base_url}/api/simulator/send",
            headers={"X-API-Key": api_key},
            json={"phone": "+15555550199", "text": "What are your opening hours?"},
        )
        r.raise_for_status()
        # A live model may write "8:00 AM" where the offline rules write "08:00".
        _require("8:00" in (r.json().get("reply") or ""), f"Unexpected FAQ reply: {r.text}")

        r = client.get(
            f"{base_url}/api/admin/conversations",
            headers={"X-API-Key": api_key},
        )
        r.raise_for_status()
        _require(len(r.json()["conversations"]) >= 1, "Expected at least one conversation")

        r = client.post(
            f"{base_url}/api/admin/reminders/run",
            headers={"X-API-Key": api_key},
        )
        r.raise_for_status()
        _require("checked" in r.json(), "Expected reminders payload")

    print(f"Smoke check passed against {base_url}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
