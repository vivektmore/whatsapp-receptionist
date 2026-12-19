"""Clinic tool schemas and transactional execution handlers."""

from __future__ import annotations

import json
import secrets
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from whatsapp_receptionist.config import ClinicFacts
from whatsapp_receptionist.db import acquire_schedule_lock
from whatsapp_receptionist.errors import ConfirmationError, SchedulingError
from whatsapp_receptionist.models import (
    Appointment,
    Conversation,
    Handoff,
    Lead,
    Patient,
    PendingConfirmation,
    Provider,
)
from whatsapp_receptionist.scheduling import (
    clinic_day_status,
    ensure_utc,
    format_local_slot,
    generate_candidate_slots,
    parse_local_slot,
    validate_requested_slot,
)

CONFIRMATION_TTL_MINUTES = 15

TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "lookup_patient",
            "description": (
                "Look up the current caller's patient profile and upcoming booked appointments."
            ),
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_availability",
            "description": (
                "Check open appointment slots on a clinic date (YYYY-MM-DD) for a service code."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "date": {"type": "string", "description": "Target clinic date YYYY-MM-DD"},
                    "service_code": {
                        "type": "string",
                        "enum": ["checkup", "consultation", "whitening", "filling"],
                    },
                },
                "required": ["date"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "book_appointment",
            "description": "Book a new appointment on an available date and local clinic time.",
            "parameters": {
                "type": "object",
                "properties": {
                    "date": {"type": "string", "description": "YYYY-MM-DD"},
                    "time": {"type": "string", "description": "HH:MM in clinic local time"},
                    "service_code": {
                        "type": "string",
                        "enum": ["checkup", "consultation", "whitening", "filling"],
                    },
                    "patient_name": {"type": "string"},
                },
                "required": ["date", "time", "service_code"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "request_appointment_change",
            "description": (
                "Create a two-step confirmation token before cancelling or "
                "rescheduling an appointment."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["cancel", "reschedule"]},
                    "appointment_id": {"type": "integer"},
                    "new_date": {"type": "string", "description": "YYYY-MM-DD for reschedule"},
                    "new_time": {"type": "string", "description": "HH:MM for reschedule"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "confirm_appointment_change",
            "description": (
                "Execute a previously requested cancellation or reschedule after the patient "
                "agreed in a new message. Omit the token to use the latest open request."
            ),
            "parameters": {
                "type": "object",
                "properties": {"token": {"type": "string"}},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "capture_lead",
            "description": "Record a new-patient inquiry or sales lead in the clinic CRM table.",
            "parameters": {
                "type": "object",
                "properties": {
                    "full_name": {"type": "string"},
                    "interest": {"type": "string"},
                    "preferred_window": {"type": "string"},
                    "insurance_plan": {"type": "string"},
                    "notes": {"type": "string"},
                },
                "required": ["interest"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "handoff_to_human",
            "description": "Escalate the conversation to front-desk staff with a concise summary.",
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string"},
                    "urgency": {"type": "string", "enum": ["normal", "emergency"]},
                    "summary": {"type": "string"},
                },
                "required": ["reason", "summary"],
            },
        },
    },
]


class ToolExecutor:
    """Executes validated clinic tools inside an active SQLAlchemy session."""

    def __init__(
        self,
        session: Session,
        facts: ClinicFacts,
        timezone_name: str,
        now_utc: datetime,
    ) -> None:
        self._session = session
        self._facts = facts
        self._tz = timezone_name
        self._now = ensure_utc(now_utc)
        self._tokens_issued_this_turn: set[str] = set()

    def execute(
        self,
        name: str,
        arguments: dict[str, Any],
        conversation: Conversation,
    ) -> dict[str, Any]:
        handlers = {
            "lookup_patient": self._lookup_patient,
            "check_availability": self._check_availability,
            "book_appointment": self._book_appointment,
            "request_appointment_change": self._request_appointment_change,
            "confirm_appointment_change": self._confirm_appointment_change,
            "capture_lead": self._capture_lead,
            "handoff_to_human": self._handoff_to_human,
        }
        handler = handlers.get(name)
        if handler is None:
            return {"ok": False, "error": f"Unknown tool: {name}"}
        try:
            return handler(arguments, conversation)
        except (SchedulingError, ConfirmationError) as exc:
            return {"ok": False, "error": str(exc), "reply_hint": str(exc)}

    def _lookup_patient(
        self, arguments: dict[str, Any], conversation: Conversation
    ) -> dict[str, Any]:
        del arguments
        patient = self._session.scalar(select(Patient).where(Patient.phone == conversation.phone))
        if patient is None:
            return {
                "ok": True,
                "found": False,
                "reply_hint": (
                    "I don't see an existing patient record under this WhatsApp number yet. "
                    "I can book a new-patient visit or capture your details for our front desk."
                ),
            }
        appts = list(
            self._session.scalars(
                select(Appointment)
                .where(
                    Appointment.patient_id == patient.id,
                    Appointment.status == "booked",
                )
                .order_by(Appointment.start_at.asc())
            )
        )
        items = [
            {
                "id": a.id,
                "service_code": a.service_code,
                "start_local": format_local_slot(a.start_at, self._tz),
            }
            for a in appts
        ]
        if items:
            lines = ", ".join(
                f"#{i['id']} ({i['service_code']}) on {i['start_local']}" for i in items
            )
            hint = f"Hi {patient.full_name}! Your upcoming appointment(s): {lines}."
        else:
            hint = f"Hi {patient.full_name}! You don't have any upcoming booked appointments."
        return {
            "ok": True,
            "found": True,
            "patient_name": patient.full_name,
            "appointments": items,
            "reply_hint": hint,
        }

    def _check_availability(
        self, arguments: dict[str, Any], conversation: Conversation
    ) -> dict[str, Any]:
        del conversation
        date_str = str(arguments.get("date", ""))
        service_code = str(arguments.get("service_code", "checkup"))
        service = self._facts.service_by_code(service_code)
        if service is None:
            raise SchedulingError(f"Unknown service code: {service_code}")
        try:
            target_date = date.fromisoformat(date_str)
        except ValueError as exc:
            raise SchedulingError(f"Invalid date format: {date_str}") from exc

        is_open, reason = clinic_day_status(self._facts, target_date)
        if not is_open:
            return {
                "ok": True,
                "open": False,
                "reason": reason,
                "slots": [],
                "reply_hint": (
                    f"Swanvik Dental Studio is closed on {date_str} ({reason}). "
                    "Please pick another weekday."
                ),
            }

        existing = self._booked_ranges()
        slots = generate_candidate_slots(
            self._facts, target_date, service, self._tz, existing, self._now
        )
        formatted = [format_local_slot(s, self._tz) for s in slots[:6]]
        if not formatted:
            hint = (
                f"No open slots remain on {date_str} for {service.name}. "
                "Would you like another day?"
            )
        else:
            hint = (
                f"Open slots on {date_str} for {service.name} (${service.price_usd}): "
                + "; ".join(formatted)
                + ". Reply with your preferred time to book."
            )
        return {
            "ok": True,
            "open": True,
            "service": service.name,
            "slots": formatted,
            "reply_hint": hint,
        }

    def _book_appointment(
        self, arguments: dict[str, Any], conversation: Conversation
    ) -> dict[str, Any]:
        date_str = str(arguments.get("date", ""))
        time_str = str(arguments.get("time", ""))
        service_code = str(arguments.get("service_code", "checkup"))
        service = self._facts.service_by_code(service_code)
        if service is None:
            raise SchedulingError(f"Unknown service code: {service_code}")

        acquire_schedule_lock(self._session)
        start_utc = parse_local_slot(date_str, time_str, self._tz)
        end_utc = validate_requested_slot(
            self._facts, start_utc, service, self._tz, self._booked_ranges(), self._now
        )

        patient = self._session.scalar(select(Patient).where(Patient.phone == conversation.phone))
        if patient is None:
            full_name = str(arguments.get("patient_name") or "WhatsApp Patient").strip()
            patient = Patient(phone=conversation.phone, full_name=full_name)
            self._session.add(patient)
            self._session.flush()

        provider = self._session.scalar(
            select(Provider).where(Provider.active.is_(True)).order_by(Provider.id.asc())
        )
        if provider is None:
            raise SchedulingError("No active clinic providers are configured.")

        appt = Appointment(
            patient_id=patient.id,
            provider_id=provider.id,
            service_code=service.code,
            start_at=start_utc,
            end_at=end_utc,
            status="booked",
            notes="Booked via WhatsApp",
        )
        self._session.add(appt)
        self._session.flush()

        local_label = format_local_slot(start_utc, self._tz)
        return {
            "ok": True,
            "appointment_id": appt.id,
            "provider_name": provider.name,
            "start_local": local_label,
            "reply_hint": (
                f"Booked! Appointment #{appt.id} for {service.name} with {provider.name} "
                f"is confirmed for {local_label}."
            ),
        }

    def _request_appointment_change(
        self, arguments: dict[str, Any], conversation: Conversation
    ) -> dict[str, Any]:
        action = str(arguments.get("action", "")).lower()
        if action not in {"cancel", "reschedule"}:
            raise ConfirmationError(f"Unsupported change action: {action}")

        patient = self._session.scalar(select(Patient).where(Patient.phone == conversation.phone))
        if patient is None:
            raise ConfirmationError("No patient record found for this WhatsApp number.")

        appt_id = arguments.get("appointment_id")
        if appt_id is not None:
            appt = self._session.scalar(
                select(Appointment).where(
                    Appointment.id == _as_int(appt_id),
                    Appointment.patient_id == patient.id,
                    Appointment.status == "booked",
                )
            )
        else:
            appt = self._session.scalar(
                select(Appointment)
                .where(Appointment.patient_id == patient.id, Appointment.status == "booked")
                .order_by(Appointment.start_at.asc())
            )
        if appt is None:
            raise ConfirmationError("You don't have an active booked appointment to change.")

        payload: dict[str, Any] = {}
        if action == "reschedule":
            new_date = str(arguments.get("new_date", ""))
            new_time = str(arguments.get("new_time", ""))
            service = self._facts.service_by_code(appt.service_code)
            if service is None:
                raise SchedulingError(f"Unknown service code: {appt.service_code}")
            new_start = parse_local_slot(new_date, new_time, self._tz)
            new_end = validate_requested_slot(
                self._facts,
                new_start,
                service,
                self._tz,
                self._booked_ranges(exclude_id=appt.id),
                self._now,
            )
            payload = {"new_start_iso": new_start.isoformat(), "new_end_iso": new_end.isoformat()}
            change_desc = (
                f"reschedule appointment #{appt.id} to {format_local_slot(new_start, self._tz)}"
            )
        else:
            change_desc = (
                f"cancel appointment #{appt.id} on {format_local_slot(appt.start_at, self._tz)}"
            )

        token = f"CNF-{secrets.token_hex(3).upper()}"
        pending = PendingConfirmation(
            token=token,
            conversation_id=conversation.id,
            action=action,
            appointment_id=appt.id,
            payload_json=json.dumps(payload),
            expires_at=self._now + timedelta(minutes=CONFIRMATION_TTL_MINUTES),
        )
        self._session.add(pending)
        self._session.flush()
        self._tokens_issued_this_turn.add(token)

        return {
            "ok": True,
            "confirmation_required": True,
            "token": token,
            "appointment_id": appt.id,
            "reply_hint": (
                f"Please confirm that you want to {change_desc}. "
                f"Reply YES or {token} within {CONFIRMATION_TTL_MINUTES} minutes to confirm."
            ),
        }

    def _confirm_appointment_change(
        self, arguments: dict[str, Any], conversation: Conversation
    ) -> dict[str, Any]:
        token = str(arguments.get("token", "")).strip().upper()
        stmt = select(PendingConfirmation).where(
            PendingConfirmation.conversation_id == conversation.id
        )
        if token:
            stmt = stmt.where(PendingConfirmation.token == token)
        else:
            stmt = stmt.where(PendingConfirmation.consumed_at.is_(None)).order_by(
                PendingConfirmation.expires_at.desc()
            )
        pending = self._session.scalar(stmt.limit(1))
        if pending is None:
            raise ConfirmationError("Invalid confirmation code. Please request the change again.")
        if pending.token in self._tokens_issued_this_turn:
            # The model may not answer its own question: the patient has to reply first.
            raise ConfirmationError(
                f"Please reply YES or {pending.token} to confirm this change first."
            )
        if pending.consumed_at is not None:
            raise ConfirmationError("That confirmation code was already used.")
        if ensure_utc(pending.expires_at) < self._now:
            raise ConfirmationError(
                "That confirmation code has expired. Please request the change again."
            )

        acquire_schedule_lock(self._session)
        appt = self._session.get(Appointment, pending.appointment_id)
        if appt is None or appt.status != "booked":
            raise ConfirmationError("The target appointment is no longer active.")

        if pending.action == "cancel":
            appt.status = "cancelled"
            pending.consumed_at = self._now
            self._session.flush()
            return {
                "ok": True,
                "action": "cancelled",
                "appointment_id": appt.id,
                "reply_hint": f"Confirmed — appointment #{appt.id} has been cancelled.",
            }

        payload: dict[str, Any] = json.loads(pending.payload_json)
        new_start = datetime.fromisoformat(str(payload["new_start_iso"]))
        new_end = datetime.fromisoformat(str(payload["new_end_iso"]))
        service = self._facts.service_by_code(appt.service_code)
        if service is None:
            raise SchedulingError(f"Unknown service code: {appt.service_code}")
        validate_requested_slot(
            self._facts,
            new_start,
            service,
            self._tz,
            self._booked_ranges(exclude_id=appt.id),
            self._now,
        )
        appt.start_at = new_start
        appt.end_at = new_end
        appt.reminder_sent_at = None
        pending.consumed_at = self._now
        self._session.flush()
        local_label = format_local_slot(new_start, self._tz)
        return {
            "ok": True,
            "action": "rescheduled",
            "appointment_id": appt.id,
            "start_local": local_label,
            "reply_hint": f"Confirmed — appointment #{appt.id} has been moved to {local_label}.",
        }

    def _capture_lead(
        self, arguments: dict[str, Any], conversation: Conversation
    ) -> dict[str, Any]:
        lead = Lead(
            phone=conversation.phone,
            full_name=str(arguments.get("full_name") or "").strip(),
            interest=str(arguments.get("interest") or "General inquiry").strip(),
            preferred_window=str(arguments.get("preferred_window") or "").strip(),
            insurance_plan=str(arguments.get("insurance_plan") or "").strip(),
            status="new",
            notes=str(arguments.get("notes") or "").strip(),
        )
        self._session.add(lead)
        self._session.flush()
        return {
            "ok": True,
            "lead_id": lead.id,
            "reply_hint": (
                f"Thanks! I've noted your inquiry for {lead.interest} (reference #{lead.id}). "
                "Our team will follow up, or reply with a date if you'd like to book right now."
            ),
        }

    def _handoff_to_human(
        self, arguments: dict[str, Any], conversation: Conversation
    ) -> dict[str, Any]:
        reason = str(arguments.get("reason") or "staff_requested").strip()
        urgency = str(arguments.get("urgency") or "normal").strip().lower()
        if urgency not in {"normal", "emergency"}:
            urgency = "normal"
        summary = str(arguments.get("summary") or "Caller requested front-desk assistance.").strip()

        handoff = Handoff(
            conversation_id=conversation.id,
            reason=reason,
            urgency=urgency,
            summary=summary,
            status="open",
        )
        conversation.status = "handed_off"
        self._session.add(handoff)
        self._session.flush()

        if urgency == "emergency":
            hint = (
                "This sounds urgent — I've alerted our front desk immediately with a summary. "
                "If you have heavy bleeding, facial swelling, or trouble breathing, please call "
                "911 or go to the nearest emergency room right away."
            )
        else:
            hint = (
                "I've passed this conversation to our front-desk team with a summary. "
                "A staff member will reply here shortly."
            )
        return {
            "ok": True,
            "handoff_id": handoff.id,
            "urgency": urgency,
            "reply_hint": hint,
        }

    def _booked_ranges(self, exclude_id: int | None = None) -> list[tuple[datetime, datetime]]:
        stmt = select(Appointment.start_at, Appointment.end_at).where(
            Appointment.status == "booked"
        )
        if exclude_id is not None:
            stmt = stmt.where(Appointment.id != exclude_id)
        rows = self._session.execute(stmt).all()
        return [(row[0], row[1]) for row in rows]


def _as_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError) as exc:
        raise ConfirmationError(f"Invalid appointment number: {value}") from exc
