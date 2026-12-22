"""Core WhatsApp receptionist orchestration, guardrails, reminders, and admin actions."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from whatsapp_receptionist import log_setup
from whatsapp_receptionist.config import (
    ClinicFacts,
    Settings,
    load_clinic_facts,
    render_system_prompt,
)
from whatsapp_receptionist.db import acquire_conversation_lock, session_scope
from whatsapp_receptionist.errors import ProviderError, WindowClosedError
from whatsapp_receptionist.log_setup import configure_logging as configure_logging
from whatsapp_receptionist.models import (
    Appointment,
    AuditLog,
    Conversation,
    Handoff,
    Message,
    Patient,
    ReminderRunResult,
    TurnOutcome,
    utcnow,
)
from whatsapp_receptionist.providers import LLMProvider
from whatsapp_receptionist.scheduling import (
    ensure_utc,
    format_local_slot,
    is_within_customer_window,
    normalize_phone,
)
from whatsapp_receptionist.tools import TOOL_SCHEMAS, ToolExecutor
from whatsapp_receptionist.transport import WhatsAppTransport

MAX_TOOL_ROUNDS = 5
HISTORY_LIMIT = 12
REMINDER_TEMPLATE_NAME = "appointment_reminder_v1"

logger = logging.getLogger("whatsapp_receptionist")


def _log_event(event: str, level: int = logging.INFO, **fields: Any) -> None:
    scrubbed = log_setup.redact_fields(fields)
    payload = {"event": event, "ts": datetime.now(UTC).isoformat(), **scrubbed}
    logger.log(level, json.dumps(payload, default=str))


class WhatsAppService:
    """Coordinates inbound WhatsApp turns, guardrails, reminders, and staff inbox actions."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        provider: LLMProvider,
        transport: WhatsAppTransport,
        settings: Settings,
        facts: ClinicFacts | None = None,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._sessions = session_factory
        self._provider = provider
        self._transport = transport
        self._settings = settings
        self._facts = facts or load_clinic_facts()
        self._clock = clock

    def handle_inbound_message(
        self,
        raw_phone: str,
        body: str,
        wamid: str | None = None,
    ) -> TurnOutcome:
        """Process one inbound WhatsApp message with deduplication, locks, and guardrails."""
        t0 = time.perf_counter()
        phone = normalize_phone(raw_phone)
        clean_body = body.strip()
        now = ensure_utc(self._clock())

        with session_scope(self._sessions) as session:
            acquire_conversation_lock(session, phone)

            if wamid:
                existing = session.scalar(select(Message).where(Message.wamid == wamid))
                if existing is not None:
                    conv = session.get(Conversation, existing.conversation_id)
                    assert conv is not None  # noqa: S101
                    _log_event("webhook_duplicate_ignored", wamid=wamid, phone=phone)
                    return TurnOutcome(
                        conversation_id=conv.id,
                        phone=phone,
                        status=conv.status,
                        duplicate=True,
                        latency_ms=int((time.perf_counter() - t0) * 1000),
                    )

            conversation = self._get_or_create_conversation(session, phone, now)
            conversation.last_inbound_at = now
            conversation.updated_at = now

            session.add(
                Message(
                    conversation_id=conversation.id,
                    wamid=wamid,
                    direction="inbound",
                    sender_type="patient",
                    message_type="text",
                    body=clean_body,
                    created_at=now,
                )
            )
            session.flush()

            # Deterministic handoff silence: never let the bot talk over front-desk staff.
            if conversation.status == "handed_off":
                latency_ms = int((time.perf_counter() - t0) * 1000)
                session.add(
                    AuditLog(
                        conversation_id=conversation.id,
                        event_type="suppressed_by_handoff",
                        latency_ms=latency_ms,
                        details_json=json.dumps({"phone": phone}),
                        created_at=now,
                    )
                )
                _log_event("turn_suppressed_by_handoff", conversation_id=conversation.id)
                return TurnOutcome(
                    conversation_id=conversation.id,
                    phone=phone,
                    status=conversation.status,
                    suppressed_by_handoff=True,
                    latency_ms=latency_ms,
                )

            executor = ToolExecutor(session, self._facts, self._settings.clinic_timezone, now)

            # Deterministic emergency guardrail before calling the LLM.
            if self._is_emergency(clean_body):
                result = executor.execute(
                    "handoff_to_human",
                    {
                        "reason": "emergency_keyword_guardrail",
                        "urgency": "emergency",
                        "summary": f"Emergency reported via WhatsApp: {clean_body[:200]}",
                    },
                    conversation,
                )
                reply_text = str(result["reply_hint"])
                self._send_and_record_text(session, conversation, reply_text, "assistant", now)
                latency_ms = int((time.perf_counter() - t0) * 1000)
                session.add(
                    AuditLog(
                        conversation_id=conversation.id,
                        event_type="emergency_handoff",
                        provider="guardrail",
                        model="deterministic",
                        tools_called="handoff_to_human",
                        latency_ms=latency_ms,
                        created_at=now,
                    )
                )
                _log_event("emergency_handoff_triggered", conversation_id=conversation.id)
                return TurnOutcome(
                    conversation_id=conversation.id,
                    phone=phone,
                    status=conversation.status,
                    reply=reply_text,
                    tools_called=["handoff_to_human"],
                    latency_ms=latency_ms,
                )

            if self._settings.automation_paused:
                # Kill switch: no model call; the chat goes to the front desk, and later messages
                # stay silent because the conversation is now handed off.
                executor.execute(
                    "handoff_to_human",
                    {
                        "reason": "automation_paused",
                        "urgency": "normal",
                        "summary": "Automated replies are paused; front desk to reply.",
                    },
                    conversation,
                )
                reply_text = (
                    "Thanks for your message. Our front desk will reply to you here shortly."
                )
                self._send_and_record_text(session, conversation, reply_text, "assistant", now)
                latency_ms = int((time.perf_counter() - t0) * 1000)
                session.add(
                    AuditLog(
                        conversation_id=conversation.id,
                        event_type="automation_paused_handoff",
                        provider="kill_switch",
                        model="deterministic",
                        tools_called="handoff_to_human",
                        latency_ms=latency_ms,
                        created_at=now,
                    )
                )
                _log_event("automation_paused_handoff", conversation_id=conversation.id)
                return TurnOutcome(
                    conversation_id=conversation.id,
                    phone=phone,
                    status=conversation.status,
                    reply=reply_text,
                    tools_called=["handoff_to_human"],
                    latency_ms=latency_ms,
                )

            reply_text, tools_called, prompt_tokens, completion_tokens = self._run_agent_loop(
                session, conversation, executor, now
            )

            self._send_and_record_text(session, conversation, reply_text, "assistant", now)
            latency_ms = int((time.perf_counter() - t0) * 1000)
            cost_usd = self._estimate_cost(prompt_tokens, completion_tokens)
            session.add(
                AuditLog(
                    conversation_id=conversation.id,
                    event_type="assistant_turn",
                    provider=self._provider.name,
                    model=self._provider.model_name,
                    tools_called=",".join(tools_called),
                    latency_ms=latency_ms,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    estimated_cost_usd=cost_usd,
                    created_at=now,
                )
            )
            _log_event(
                "assistant_turn_completed",
                conversation_id=conversation.id,
                tools=tools_called,
                latency_ms=latency_ms,
                cost_usd=cost_usd,
            )
            return TurnOutcome(
                conversation_id=conversation.id,
                phone=phone,
                status=conversation.status,
                reply=reply_text,
                tools_called=tools_called,
                latency_ms=latency_ms,
                estimated_cost_usd=cost_usd,
            )

    def admin_reply(self, conversation_id: int, text: str, *, phone: str) -> dict[str, Any]:
        """Allow front-desk staff to send a reply from the Admin Inbox UI."""
        now = ensure_utc(self._clock())
        with session_scope(self._sessions) as session:
            conv = session.get(Conversation, conversation_id)
            if conv is None or conv.phone != phone:
                raise KeyError(f"Conversation {conversation_id} not found")
            self._send_and_record_text(session, conv, text.strip(), "staff", now)
            session.add(
                AuditLog(
                    conversation_id=conv.id,
                    event_type="staff_reply",
                    created_at=now,
                )
            )
            return {"conversation_id": conv.id, "status": conv.status, "sent": True}

    def admin_resolve_handoff(self, conversation_id: int, *, phone: str) -> dict[str, Any]:
        """Mark open handoffs resolved and return the conversation to active status."""
        now = ensure_utc(self._clock())
        with session_scope(self._sessions) as session:
            conv = session.get(Conversation, conversation_id)
            if conv is None or conv.phone != phone:
                raise KeyError(f"Conversation {conversation_id} not found")
            open_handoffs = list(
                session.scalars(
                    select(Handoff).where(
                        Handoff.conversation_id == conv.id,
                        Handoff.status == "open",
                    )
                )
            )
            for handoff in open_handoffs:
                handoff.status = "resolved"
                handoff.resolved_at = now
            conv.status = "active"
            conv.updated_at = now
            session.add(
                AuditLog(
                    conversation_id=conv.id,
                    event_type="handoff_resolved",
                    details_json=json.dumps({"resolved_count": len(open_handoffs)}),
                    created_at=now,
                )
            )
            return {
                "conversation_id": conv.id,
                "status": conv.status,
                "resolved_handoffs": len(open_handoffs),
            }

    def run_due_reminders(self, horizon_hours: int = 48) -> ReminderRunResult:
        """Send approved Meta template reminders for upcoming booked appointments."""
        now = ensure_utc(self._clock())
        cutoff = now + timedelta(hours=horizon_hours)
        checked = 0
        sent = 0
        skipped = 0
        details: list[dict[str, Any]] = []

        with session_scope(self._sessions) as session:
            appts = list(
                session.scalars(
                    select(Appointment)
                    .where(
                        Appointment.status == "booked",
                        Appointment.reminder_sent_at.is_(None),
                        Appointment.start_at >= now,
                        Appointment.start_at <= cutoff,
                    )
                    .order_by(Appointment.start_at.asc())
                )
            )
            for appt in appts:
                checked += 1
                patient = session.get(Patient, appt.patient_id)
                if patient is None:
                    skipped += 1
                    continue
                conv = self._get_or_create_conversation(session, patient.phone, now)
                local_slot = format_local_slot(appt.start_at, self._settings.clinic_timezone)
                params = [patient.full_name, local_slot, self._facts.name]
                self._transport.send_template(
                    to_phone=patient.phone,
                    template_name=REMINDER_TEMPLATE_NAME,
                    parameters=params,
                )
                body_preview = (
                    f"[Template {REMINDER_TEMPLATE_NAME}] Reminder for {patient.full_name}: "
                    f"your appointment at {self._facts.name} is on {local_slot}."
                )
                session.add(
                    Message(
                        conversation_id=conv.id,
                        direction="outbound",
                        sender_type="system",
                        message_type="template",
                        template_name=REMINDER_TEMPLATE_NAME,
                        body=body_preview,
                        created_at=now,
                    )
                )
                appt.reminder_sent_at = now
                sent += 1
                details.append(
                    {
                        "appointment_id": appt.id,
                        "phone": patient.phone,
                        "template_name": REMINDER_TEMPLATE_NAME,
                        "slot": local_slot,
                    }
                )
                session.add(
                    AuditLog(
                        conversation_id=conv.id,
                        event_type="reminder_template_sent",
                        details_json=json.dumps({"appointment_id": appt.id}),
                        created_at=now,
                    )
                )

        return ReminderRunResult(checked=checked, sent=sent, skipped=skipped, details=details)

    def _run_agent_loop(
        self,
        session: Session,
        conversation: Conversation,
        executor: ToolExecutor,
        now: datetime,
    ) -> tuple[str, list[str], int, int]:
        timezone_name = self._settings.clinic_timezone
        clinic_today = now.astimezone(ZoneInfo(timezone_name)).date()
        system_prompt = render_system_prompt(self._facts, clinic_today, timezone_name)
        history = self._load_chat_history(session, conversation.id)
        messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}, *history]

        tools_called: list[str] = []
        prompt_tokens = 0
        completion_tokens = 0

        try:
            for _ in range(MAX_TOOL_ROUNDS):
                resp = self._provider.chat(messages, TOOL_SCHEMAS)
                prompt_tokens += resp.prompt_tokens
                completion_tokens += resp.completion_tokens

                if not resp.tool_calls:
                    reply = resp.content.strip() or "How else can I help you today?"
                    return reply, tools_called, prompt_tokens, completion_tokens

                messages.append(
                    {
                        "role": "assistant",
                        "content": resp.content,
                        "tool_calls": [
                            {
                                "id": tc.id,
                                "type": "function",
                                "function": {
                                    "name": tc.name,
                                    "arguments": json.dumps(tc.arguments),
                                },
                            }
                            for tc in resp.tool_calls
                        ],
                    }
                )
                for tc in resp.tool_calls:
                    tools_called.append(tc.name)
                    tool_result = executor.execute(tc.name, tc.arguments, conversation)
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "content": json.dumps(tool_result),
                        }
                    )
        except ProviderError as exc:
            _log_event(
                "provider_error_fallback",
                level=logging.WARNING,
                error=str(exc),
                conversation_id=conversation.id,
            )
            executor.execute(
                "handoff_to_human",
                {
                    "reason": "llm_provider_unavailable",
                    "urgency": "normal",
                    "summary": "Automated assistant unavailable; handed off to front desk.",
                },
                conversation,
            )
            tools_called.append("handoff_to_human")
            return (
                "I'm having trouble connecting right now, so I've passed your message to our "
                "front desk. Someone will reply shortly.",
                tools_called,
                prompt_tokens,
                completion_tokens,
            )

        # The model kept calling tools without answering: hand the chat to staff.
        executor.execute(
            "handoff_to_human",
            {
                "reason": "tool_round_limit",
                "urgency": "normal",
                "summary": "Automated assistant could not complete the request.",
            },
            conversation,
        )
        tools_called.append("handoff_to_human")
        return (
            "I've shared your request with our front desk so they can assist you directly.",
            tools_called,
            prompt_tokens,
            completion_tokens,
        )

    def _send_and_record_text(
        self,
        session: Session,
        conversation: Conversation,
        body: str,
        sender_type: str,
        now: datetime,
    ) -> None:
        if not is_within_customer_window(conversation.last_inbound_at, now):
            raise WindowClosedError(
                "Cannot send free-form WhatsApp text outside the 24-hour customer window; "
                "use an approved template message instead."
            )
        self._transport.send_text(conversation.phone, body)
        session.add(
            Message(
                conversation_id=conversation.id,
                direction="outbound",
                sender_type=sender_type,
                message_type="text",
                body=body,
                created_at=now,
            )
        )
        conversation.updated_at = now

    def _load_chat_history(self, session: Session, conversation_id: int) -> list[dict[str, Any]]:
        rows = list(
            session.scalars(
                select(Message)
                .where(Message.conversation_id == conversation_id)
                .order_by(Message.id.desc())
                .limit(HISTORY_LIMIT)
            )
        )
        rows.reverse()
        result: list[dict[str, Any]] = []
        for msg in rows:
            role = "user" if msg.direction == "inbound" else "assistant"
            result.append({"role": role, "content": msg.body})
        return result

    def _get_or_create_conversation(
        self, session: Session, phone: str, now: datetime
    ) -> Conversation:
        conv = session.scalar(select(Conversation).where(Conversation.phone == phone))
        if conv is None:
            conv = Conversation(phone=phone, status="active", created_at=now, updated_at=now)
            session.add(conv)
            session.flush()
        return conv

    def _is_emergency(self, text: str) -> bool:
        lower = text.lower()
        return any(kw in lower for kw in self._facts.emergency_keywords)

    def _estimate_cost(self, prompt_tokens: int, completion_tokens: int) -> float:
        in_cost = (prompt_tokens / 1_000_000) * self._settings.input_cost_per_million
        out_cost = (completion_tokens / 1_000_000) * self._settings.output_cost_per_million
        return round(in_cost + out_cost, 6)
