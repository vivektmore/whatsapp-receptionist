"""API integration tests for health, Meta webhooks, simulator, and Admin Inbox."""

from __future__ import annotations

import json

from fastapi.testclient import TestClient

from whatsapp_receptionist.api import create_app
from whatsapp_receptionist.config import Settings
from whatsapp_receptionist.db import build_engine
from whatsapp_receptionist.models import Base
from whatsapp_receptionist.providers import FakeProvider
from whatsapp_receptionist.security import compute_meta_signature
from whatsapp_receptionist.transport import SimulatorTransport


def test_health_and_ui_index(api_client: TestClient) -> None:
    r = api_client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"

    ui = api_client.get("/")
    assert ui.status_code == 200
    assert "Swanvik WhatsApp Receptionist" in ui.text


def test_meta_webhook_verification_and_signed_post(api_client: TestClient) -> None:
    bad_verify = api_client.get(
        "/webhook",
        params={"hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "999"},
    )
    assert bad_verify.status_code == 403

    good_verify = api_client.get(
        "/webhook",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "test-verify-token",
            "hub.challenge": "12345",
        },
    )
    assert good_verify.status_code == 200
    assert good_verify.text == "12345"

    payload = {
        "entry": [
            {
                "changes": [
                    {
                        "value": {
                            "messages": [
                                {
                                    "from": "15550177",
                                    "id": "wamid.api.1",
                                    "type": "text",
                                    "text": {"body": "What are your opening hours?"},
                                }
                            ]
                        }
                    }
                ]
            }
        ]
    }
    raw = json.dumps(payload).encode("utf-8")

    # Unsigned rejected
    unauth = api_client.post("/webhook", content=raw, headers={"Content-Type": "application/json"})
    assert unauth.status_code == 401

    # Valid signature accepted
    sig = compute_meta_signature(raw, "test-app-secret")
    ok = api_client.post(
        "/webhook",
        content=raw,
        headers={"Content-Type": "application/json", "X-Hub-Signature-256": sig},
    )
    assert ok.status_code == 200
    assert ok.json()["queued"] == 1


def test_simulator_and_admin_inbox_endpoints(api_client: TestClient) -> None:
    # Admin requires API key
    assert api_client.get("/api/admin/conversations").status_code == 401

    sim = api_client.post(
        "/api/simulator/send",
        json={"phone": "+15550180", "text": "I want to speak to a human please"},
    )
    assert sim.status_code == 200
    conv_id = sim.json()["conversation_id"]
    assert sim.json()["status"] == "handed_off"

    headers = {"X-API-Key": "test-admin-key"}
    convs = api_client.get("/api/admin/conversations", headers=headers)
    assert convs.status_code == 200
    assert len(convs.json()["conversations"]) == 1

    reply = api_client.post(
        f"/api/admin/conversations/{conv_id}/reply",
        headers=headers,
        json={"phone": "+15550180", "text": "Hi, this is front desk!"},
    )
    assert reply.status_code == 200

    # An inbox left open from before a database reset shows another patient under this number.
    for action, body in (("reply", {"text": "Your results are in"}), ("resolve", {})):
        stale = api_client.post(
            f"/api/admin/conversations/{conv_id}/{action}",
            headers=headers,
            json={"phone": "+15550199", **body},
        )
        assert stale.status_code == 404
    conv = api_client.get("/api/admin/conversations", headers=headers).json()["conversations"][0]
    assert conv["status"] == "handed_off"
    assert "Your results are in" not in [m["body"] for m in conv["messages"]]

    resolve = api_client.post(
        f"/api/admin/conversations/{conv_id}/resolve",
        headers=headers,
        json={"phone": "+15550180"},
    )
    assert resolve.status_code == 200
    assert resolve.json()["status"] == "active"

    appts = api_client.get("/api/admin/appointments", headers=headers)
    assert appts.status_code == 200
    assert len(appts.json()["appointments"]) >= 1

    leads = api_client.get("/api/admin/leads", headers=headers)
    assert leads.status_code == 200

    rem = api_client.post("/api/admin/reminders/run", headers=headers)
    assert rem.status_code == 200
    assert rem.json()["sent"] >= 1


def test_simulator_route_is_off_with_the_live_meta_transport(
    tmp_path: object, settings: Settings
) -> None:
    from pathlib import Path

    db_file = Path(str(tmp_path)) / "live.db"
    cfg = settings.model_copy(
        update={
            "database_url_admin": f"sqlite:///{db_file}",
            "database_url_app": f"sqlite:///{db_file}",
            "whatsapp_transport": "meta",
        }
    )
    engine = build_engine(cfg.effective_app_database_url)
    Base.metadata.create_all(engine)
    engine.dispose()
    app = create_app(settings=cfg, provider=FakeProvider(), transport=SimulatorTransport())
    with TestClient(app) as client:
        r = client.post(
            "/api/simulator/send",
            json={"phone": "+15555550142", "text": "Book a cleaning tomorrow at 10"},
        )
    assert r.status_code == 404


def test_simulator_needs_the_admin_key_in_production(tmp_path: object, settings: Settings) -> None:
    cfg = settings.model_copy(
        update={
            "app_env": "production",
            "database_url_admin": f"sqlite:///{tmp_path}/prod.db",
            "database_url_app": f"sqlite:///{tmp_path}/prod.db",
        }
    )
    engine = build_engine(cfg.effective_app_database_url)
    Base.metadata.create_all(engine)
    engine.dispose()
    message = {"phone": "+15555550143", "text": "What are your opening hours?"}
    app = create_app(settings=cfg, provider=FakeProvider(), transport=SimulatorTransport())
    with TestClient(app) as client:
        assert client.post("/api/simulator/send", json=message).status_code == 401
        ok = client.post(
            "/api/simulator/send", json=message, headers={"X-API-Key": "test-admin-key"}
        )
    assert ok.status_code == 200


def test_kill_switch_shows_in_health_and_blocks_reminders(
    tmp_path: object, settings: Settings
) -> None:
    from pathlib import Path

    db_file = Path(str(tmp_path)) / "paused.db"
    cfg = settings.model_copy(
        update={
            "database_url_admin": f"sqlite:///{db_file}",
            "database_url_app": f"sqlite:///{db_file}",
            "automation_paused": True,
        }
    )
    Base.metadata.create_all(build_engine(cfg.effective_app_database_url))
    with TestClient(create_app(settings=cfg)) as client:
        assert client.get("/health").json()["automation"] == "paused"
        res = client.post("/api/admin/reminders/run", headers={"X-API-Key": "test-admin-key"})
        assert res.status_code == 503
