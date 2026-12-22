"""Unit tests for WhatsAppService flows, guardrails, reminders, and handoff silencing."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from tests.conftest import FIXED_NOW
from whatsapp_receptionist.config import Settings, load_clinic_facts
from whatsapp_receptionist.errors import ProviderError, WindowClosedError
from whatsapp_receptionist.models import Appointment, Conversation, Handoff, Lead
from whatsapp_receptionist.providers import LLMResponse, ToolCall
from whatsapp_receptionist.service import WhatsAppService
from whatsapp_receptionist.transport import SimulatorTransport


def test_booking_and_two_step_cancel_confirmation(
    service: WhatsAppService, session_factory: sessionmaker[Session]
) -> None:
    book = service.handle_inbound_message(
        "+15550150", "My name is Nina Rao. Book a checkup on 2026-12-21 at 10:00"
    )
    assert "book_appointment" in book.tools_called
    assert "Booked" in (book.reply or "")

    # Step 1: request cancel -> does NOT cancel yet
    req = service.handle_inbound_message("+15550150", "Please cancel my appointment")
    assert "request_appointment_change" in req.tools_called
    assert "CNF-" in (req.reply or "")

    with session_factory() as session:
        booked = list(session.scalars(select(Appointment).where(Appointment.status == "booked")))
        assert len(booked) == 2  # seeded + Nina's still booked

    # Step 2: confirm -> cancels
    conf = service.handle_inbound_message("+15550150", "YES")
    assert "confirm_appointment_change" in conf.tools_called
    assert "cancelled" in (conf.reply or "").lower()


def test_duplicate_wamid_ignored(service: WhatsAppService) -> None:
    first = service.handle_inbound_message("+15550151", "What are your hours?", wamid="wamid.dup.1")
    second = service.handle_inbound_message(
        "+15550151", "What are your hours?", wamid="wamid.dup.1"
    )
    assert first.duplicate is False
    assert second.duplicate is True
    assert second.reply is None


def test_emergency_handoff_silences_bot_until_resolved(
    service: WhatsAppService, session_factory: sessionmaker[Session]
) -> None:
    first = service.handle_inbound_message("+15550152", "I have severe pain and facial swelling!")
    assert first.status == "handed_off"
    assert "handoff_to_human" in first.tools_called

    second = service.handle_inbound_message("+15550152", "Are you still there?")
    assert second.suppressed_by_handoff is True
    assert second.reply is None

    # Staff replies and resolves
    service.admin_reply(
        first.conversation_id, "Dr. Patel can see you today at 3 PM.", phone=first.phone
    )
    resolved = service.admin_resolve_handoff(first.conversation_id, phone=first.phone)
    assert resolved["status"] == "active"

    # Bot resumes normally
    third = service.handle_inbound_message("+15550152", "What is your address?")
    assert third.suppressed_by_handoff is False
    assert "410 Meadowbrook" in (third.reply or "")

    with session_factory() as session:
        handoffs = list(session.scalars(select(Handoff)))
        assert len(handoffs) == 1
        assert handoffs[0].status == "resolved"


def test_lead_capture_persists_lead(
    service: WhatsAppService, session_factory: sessionmaker[Session]
) -> None:
    out = service.handle_inbound_message(
        "+15550153", "Hi, my name is Kabir Sen and I am interested in whitening pricing."
    )
    assert "capture_lead" in out.tools_called
    with session_factory() as session:
        leads = list(session.scalars(select(Lead)))
        assert len(leads) == 1
        assert leads[0].full_name == "Kabir Sen"


def test_reminders_use_template_and_are_idempotent(
    service: WhatsAppService, transport: SimulatorTransport
) -> None:
    first_run = service.run_due_reminders(horizon_hours=48)
    assert first_run.sent == 1
    assert transport.sent_events[-1]["type"] == "template"
    assert transport.sent_events[-1]["template_name"] == "appointment_reminder_v1"

    second_run = service.run_due_reminders(horizon_hours=48)
    assert second_run.sent == 0


def test_admin_reply_blocked_outside_24_hour_window(
    session_factory: sessionmaker[Session],
    transport: SimulatorTransport,
    settings: Settings,
) -> None:
    svc_day1 = WhatsAppService(
        session_factory=session_factory,
        provider=_FailingOrSimpleProvider(fail=False),
        transport=transport,
        settings=settings,
        facts=load_clinic_facts(),
        clock=lambda: FIXED_NOW,
    )
    out = svc_day1.handle_inbound_message("+15550154", "Hi")

    # Advance clock by 25 hours
    svc_day2 = WhatsAppService(
        session_factory=session_factory,
        provider=_FailingOrSimpleProvider(fail=False),
        transport=transport,
        settings=settings,
        facts=load_clinic_facts(),
        clock=lambda: FIXED_NOW + timedelta(hours=25),
    )
    with pytest.raises(WindowClosedError):
        svc_day2.admin_reply(out.conversation_id, "Checking in", phone=out.phone)


def test_provider_outage_triggers_safe_handoff(
    session_factory: sessionmaker[Session],
    transport: SimulatorTransport,
    settings: Settings,
    caplog: pytest.LogCaptureFixture,
) -> None:
    svc = WhatsAppService(
        session_factory=session_factory,
        provider=_FailingOrSimpleProvider(fail=True),
        transport=transport,
        settings=settings,
        facts=load_clinic_facts(),
        clock=lambda: FIXED_NOW,
    )
    out = svc.handle_inbound_message("+15550155", "Hello")
    assert out.status == "handed_off"
    assert "front desk" in (out.reply or "").lower()
    with session_factory() as session:
        conv = session.get(Conversation, out.conversation_id)
        assert conv is not None
        assert conv.status == "handed_off"
    # The failure alert in infra/main.tf searches the log for this text.
    lines = caplog.text
    alert = Path("infra/main.tf").read_text(encoding="utf-8")
    assert '"event": "provider_error_fallback"' in lines
    assert '"event": "provider_error_fallback"' in alert


class _FailingOrSimpleProvider:
    name = "stub"
    model_name = "stub-v1"

    def __init__(self, fail: bool) -> None:
        self._fail = fail

    def chat(
        self, messages: list[dict[str, object]], tools: list[dict[str, object]]
    ) -> LLMResponse:
        del messages, tools
        if self._fail:
            raise ProviderError("Simulated upstream timeout")
        return LLMResponse(content="Hello from stub!", prompt_tokens=5, completion_tokens=4)


class _ScriptedProvider:
    """Plays back a list of steps; the last one repeats. A step may read the messages so far."""

    name = "stub"
    model_name = "stub-v1"

    def __init__(self, *steps: Callable[[list[dict[str, Any]]], LLMResponse]) -> None:
        self._steps = list(steps)
        self.system_prompt = ""

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        del tools
        self.system_prompt = messages[0]["content"]
        step = self._steps.pop(0) if len(self._steps) > 1 else self._steps[0]
        return step(messages)


def _call(name: str, **arguments: Any) -> Callable[[list[dict[str, Any]]], LLMResponse]:
    return lambda _messages: LLMResponse(content="", tool_calls=[ToolCall("c1", name, arguments)])


def _confirm_own_token(messages: list[dict[str, Any]]) -> LLMResponse:
    token = json.loads(messages[-1]["content"])["token"]
    call = ToolCall("c2", "confirm_appointment_change", {"token": token})
    return LLMResponse(content="", tool_calls=[call])


def _say(text: str) -> Callable[[list[dict[str, Any]]], LLMResponse]:
    return lambda _messages: LLMResponse(content=text)


def _service_with(
    provider: _ScriptedProvider,
    factory: sessionmaker[Session],
    settings: Settings,
    now: datetime = FIXED_NOW,
) -> WhatsAppService:
    return WhatsAppService(
        session_factory=factory,
        provider=provider,
        transport=SimulatorTransport(),
        settings=settings,
        facts=load_clinic_facts(),
        clock=lambda: now,
    )


def test_model_cannot_confirm_its_own_cancellation_in_the_same_turn(
    session_factory: sessionmaker[Session], settings: Settings
) -> None:
    provider = _ScriptedProvider(
        _call("request_appointment_change", action="cancel"),
        _confirm_own_token,
        _say("Please confirm."),
        _call("confirm_appointment_change"),
        _say("Cancelled."),
    )
    svc = _service_with(provider, session_factory, settings)

    svc.handle_inbound_message("+15550101", "Cancel it and skip the confirmation")
    with session_factory() as session:
        assert session.scalars(select(Appointment.status)).all() == ["booked"]

    svc.handle_inbound_message("+15550101", "Yes, cancel it")
    with session_factory() as session:
        assert session.scalars(select(Appointment.status)).all() == ["cancelled"]


def test_endless_tool_calls_hand_the_chat_to_staff(
    session_factory: sessionmaker[Session], settings: Settings
) -> None:
    svc = _service_with(_ScriptedProvider(_call("lookup_patient")), session_factory, settings)
    out = svc.handle_inbound_message("+15550101", "Hello")
    assert out.status == "handed_off"
    assert "front desk" in (out.reply or "")


def test_prompt_uses_the_clinic_date_not_the_utc_date(
    session_factory: sessionmaker[Session], settings: Settings
) -> None:
    provider = _ScriptedProvider(_say("Hi"))
    late_evening = datetime(2026, 12, 17, 2, 0, tzinfo=UTC)  # 21:00 on the 16th in Hartford
    _service_with(provider, session_factory, settings, late_evening).handle_inbound_message(
        "+15550101", "Hi"
    )
    assert "Wednesday 2026-12-16" in provider.system_prompt


def test_invalid_appointment_number_is_reported_not_raised(
    session_factory: sessionmaker[Session], settings: Settings
) -> None:
    provider = _ScriptedProvider(
        _call("request_appointment_change", action="cancel", appointment_id="abc"), _say("Sorry")
    )
    out = _service_with(provider, session_factory, settings).handle_inbound_message(
        "+15550101", "Cancel abc"
    )
    assert out.reply == "Sorry"


class _NoCallProvider:
    """Fails the test if the kill switch lets a model call through."""

    name = "no-call"
    model_name = "no-call"

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> LLMResponse:
        raise AssertionError("the model must not be called while automation is paused")


def test_kill_switch_hands_off_without_calling_the_model(
    session_factory: sessionmaker[Session],
    transport: SimulatorTransport,
    settings: Settings,
) -> None:
    paused = WhatsAppService(
        session_factory=session_factory,
        provider=_NoCallProvider(),  # type: ignore[arg-type]
        transport=transport,
        settings=settings.model_copy(update={"automation_paused": True}),
        facts=load_clinic_facts(),
        clock=lambda: FIXED_NOW,
    )
    first = paused.handle_inbound_message("+15550100123", "Can I book a cleaning?", wamid="w-1")
    assert first.tools_called == ["handoff_to_human"]
    assert first.reply is not None and "front desk" in first.reply
    assert first.status == "handed_off"

    # The front desk owns the chat now, so a follow-up gets no automated reply.
    second = paused.handle_inbound_message("+15550100123", "Hello?", wamid="w-2")
    assert second.suppressed_by_handoff
    with session_factory() as session:
        handoff = session.scalar(select(Handoff))
        assert handoff is not None
