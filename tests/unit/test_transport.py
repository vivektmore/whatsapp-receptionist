"""Unit tests for SimulatorTransport and MetaCloudTransport."""

from __future__ import annotations

import httpx
import pytest

from whatsapp_receptionist.config import Settings
from whatsapp_receptionist.errors import TransportError
from whatsapp_receptionist.transport import MetaCloudTransport, SimulatorTransport, build_transport


def test_simulator_transport_records_text_and_template() -> None:
    tr = SimulatorTransport()
    r1 = tr.send_text("+15550101", "Hello")
    r2 = tr.send_template("+15550101", "appointment_reminder_v1", ["Aarav", "Tomorrow"])
    assert r1.transport == "simulator"
    assert r2.provider_message_id.startswith("sim_tpl_")
    assert len(tr.sent_events) == 2


def test_meta_transport_requires_credentials() -> None:
    with pytest.raises(TransportError):
        MetaCloudTransport(access_token="", phone_number_id="")


def test_meta_transport_sends_text_and_template() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"messages": [{"id": "wamid.out.1"}]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    tr = MetaCloudTransport("tok", "12345", client=client)
    res_text = tr.send_text("+15550101", "Confirmed!")
    res_tpl = tr.send_template("+15550101", "appointment_reminder_v1", ["Aarav"])
    assert res_text.provider_message_id == "wamid.out.1"
    assert res_tpl.transport == "meta"
    assert len(captured) == 2


def test_build_transport_defaults_to_simulator() -> None:
    tr = build_transport(Settings(whatsapp_transport="simulator"))
    assert tr.name == "simulator"


@pytest.mark.parametrize(("status", "expected_calls"), [(429, 3), (500, 1)])
def test_meta_transport_resends_only_when_the_message_was_not_accepted(
    status: int, expected_calls: int
) -> None:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(status)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with pytest.raises(TransportError):
        MetaCloudTransport("tok", "12345", client=client).send_text("+15550101", "Hi")
    assert len(calls) == expected_calls
