"""End-to-end test against a running docker compose stack."""

from __future__ import annotations

import os

import httpx
import pytest


@pytest.mark.e2e
def test_compose_stack_end_to_end() -> None:
    base_url = os.environ.get("APP_URL", "http://127.0.0.1:8000").rstrip("/")
    api_key = os.environ.get("ADMIN_API_KEY", "wrc_local_development_key_not_secret")

    with httpx.Client(timeout=15.0) as client:
        health = client.get(f"{base_url}/health")
        assert health.status_code == 200
        assert health.json()["status"] == "ok"

        turn = client.post(
            f"{base_url}/api/simulator/send",
            json={"phone": "+15550195", "text": "Book a checkup on 2026-12-21 at 10:30"},
        )
        assert turn.status_code == 200
        assert "book_appointment" in turn.json()["tools_called"]

        convs = client.get(
            f"{base_url}/api/admin/conversations",
            headers={"X-API-Key": api_key},
        )
        assert convs.status_code == 200
        assert len(convs.json()["conversations"]) >= 1
