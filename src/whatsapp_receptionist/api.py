"""FastAPI HTTP API for Meta WhatsApp webhooks, local simulator, and Admin Inbox."""

from __future__ import annotations

import hmac
from collections.abc import Callable
from datetime import datetime
from typing import Any

from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Query, Request, Response
from fastapi.responses import HTMLResponse
from sqlalchemy import select

from whatsapp_receptionist.config import STATIC_DIR, ClinicFacts, Settings, load_clinic_facts
from whatsapp_receptionist.db import (
    build_engine,
    build_session_factory,
    check_database_health,
    session_scope,
)
from whatsapp_receptionist.errors import (
    InvalidSignatureError,
    SchedulingError,
    UnauthorizedError,
    WindowClosedError,
)
from whatsapp_receptionist.models import (
    AdminConversationRequest,
    AdminReplyRequest,
    Appointment,
    Conversation,
    Handoff,
    Lead,
    Message,
    Patient,
    ReminderRunResult,
    SimulatorMessageRequest,
    TurnOutcome,
    utcnow,
)
from whatsapp_receptionist.providers import LLMProvider, build_provider
from whatsapp_receptionist.scheduling import format_local_slot
from whatsapp_receptionist.security import verify_admin_api_key, verify_meta_signature
from whatsapp_receptionist.service import WhatsAppService, configure_logging
from whatsapp_receptionist.transport import WhatsAppTransport, build_transport


def extract_meta_inbound_messages(payload: dict[str, Any]) -> list[tuple[str, str, str]]:
    """Extract (phone, text_body, wamid) tuples from a Meta WhatsApp Cloud API webhook."""
    extracted: list[tuple[str, str, str]] = []
    for entry in payload.get("entry") or []:
        for change in entry.get("changes") or []:
            value = change.get("value") or {}
            for msg in value.get("messages") or []:
                if msg.get("type") != "text":
                    continue
                sender = str(msg.get("from") or "").strip()
                wamid = str(msg.get("id") or "").strip()
                text_body = str((msg.get("text") or {}).get("body") or "").strip()
                if sender and text_body and wamid:
                    extracted.append((sender, text_body, wamid))
    return extracted


def create_app(
    settings: Settings | None = None,
    provider: LLMProvider | None = None,
    transport: WhatsAppTransport | None = None,
    facts: ClinicFacts | None = None,
    clock: Callable[[], datetime] = utcnow,
) -> FastAPI:
    """Build and wire the FastAPI application."""
    cfg = settings or Settings()
    configure_logging(cfg.log_level)

    engine = build_engine(cfg.effective_app_database_url)
    sessions = build_session_factory(engine)
    active_provider = provider or build_provider(cfg)
    active_transport = transport or build_transport(cfg)
    clinic_facts = facts or load_clinic_facts()

    service = WhatsAppService(
        session_factory=sessions,
        provider=active_provider,
        transport=active_transport,
        settings=cfg,
        facts=clinic_facts,
        clock=clock,
    )

    app = FastAPI(title="Swanvik WhatsApp Receptionist", version="1.0.1")
    app.state.engine = engine
    app.state.service = service
    app.state.settings = cfg

    def _require_admin(x_api_key: str | None) -> None:
        try:
            verify_admin_api_key(x_api_key, cfg.admin_api_key.get_secret_value())
        except UnauthorizedError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        html_path = STATIC_DIR / "index.html"
        return HTMLResponse(content=html_path.read_text(encoding="utf-8"))

    @app.get("/health")
    def health() -> dict[str, Any]:
        db_ok = check_database_health(engine)
        if not db_ok:
            raise HTTPException(status_code=503, detail="Database health check failed")
        return {
            "status": "ok",
            "provider": active_provider.name,
            "transport": active_transport.name,
            "automation": "paused" if cfg.automation_paused else "on",
        }

    @app.get("/webhook")
    def verify_webhook(
        hub_mode: str = Query(default="", alias="hub.mode"),
        hub_verify_token: str = Query(default="", alias="hub.verify_token"),
        hub_challenge: str = Query(default="", alias="hub.challenge"),
    ) -> Response:
        if hub_mode == "subscribe" and hmac.compare_digest(
            hub_verify_token, cfg.whatsapp_verify_token.get_secret_value()
        ):
            return Response(content=hub_challenge, media_type="text/plain")
        raise HTTPException(status_code=403, detail="Webhook verification failed")

    @app.post("/webhook")
    async def receive_webhook(
        request: Request,
        background_tasks: BackgroundTasks,
        x_hub_signature_256: str | None = Header(default=None),
    ) -> dict[str, Any]:
        raw_body = await request.body()
        try:
            verify_meta_signature(
                raw_body, x_hub_signature_256, cfg.whatsapp_app_secret.get_secret_value()
            )
        except InvalidSignatureError as exc:
            raise HTTPException(status_code=401, detail=str(exc)) from exc

        payload: dict[str, Any] = await request.json()
        inbound = extract_meta_inbound_messages(payload)
        for phone, body, wamid in inbound:
            background_tasks.add_task(service.handle_inbound_message, phone, body, wamid)
        return {"status": "accepted", "queued": len(inbound)}

    @app.post("/api/simulator/send", response_model=TurnOutcome)
    def simulator_send(
        req: SimulatorMessageRequest, x_api_key: str | None = Header(default=None)
    ) -> TurnOutcome:
        if cfg.whatsapp_transport == "meta":
            # With the live transport this route would message real numbers; keep it off.
            raise HTTPException(status_code=404, detail="Not Found")
        if cfg.app_env == "production":
            # A hosted simulator spends model tokens and writes bookings: staff only.
            _require_admin(x_api_key)
        try:
            return service.handle_inbound_message(req.phone, req.text, wamid=req.wamid)
        except SchedulingError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/admin/conversations")
    def list_conversations(x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
        _require_admin(x_api_key)
        with session_scope(sessions) as session:
            convs = list(
                session.scalars(select(Conversation).order_by(Conversation.updated_at.desc()))
            )
            items: list[dict[str, Any]] = []
            for conv in convs:
                msgs = list(
                    session.scalars(
                        select(Message)
                        .where(Message.conversation_id == conv.id)
                        .order_by(Message.id.asc())
                    )
                )
                open_handoff = session.scalar(
                    select(Handoff)
                    .where(Handoff.conversation_id == conv.id, Handoff.status == "open")
                    .order_by(Handoff.id.desc())
                )
                items.append(
                    {
                        "id": conv.id,
                        "phone": conv.phone,
                        "status": conv.status,
                        "last_inbound_at": (
                            conv.last_inbound_at.isoformat() if conv.last_inbound_at else None
                        ),
                        "open_handoff": (
                            {
                                "id": open_handoff.id,
                                "reason": open_handoff.reason,
                                "urgency": open_handoff.urgency,
                                "summary": open_handoff.summary,
                            }
                            if open_handoff
                            else None
                        ),
                        "messages": [
                            {
                                "id": m.id,
                                "direction": m.direction,
                                "sender_type": m.sender_type,
                                "message_type": m.message_type,
                                "body": m.body,
                                "created_at": m.created_at.isoformat(),
                            }
                            for m in msgs
                        ],
                    }
                )
            return {"conversations": items}

    @app.post("/api/admin/conversations/{conversation_id}/reply")
    def admin_reply(
        conversation_id: int,
        req: AdminReplyRequest,
        x_api_key: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _require_admin(x_api_key)
        try:
            return service.admin_reply(conversation_id, req.text, phone=req.phone)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except WindowClosedError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    @app.post("/api/admin/conversations/{conversation_id}/resolve")
    def admin_resolve(
        conversation_id: int,
        req: AdminConversationRequest,
        x_api_key: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _require_admin(x_api_key)
        try:
            return service.admin_resolve_handoff(conversation_id, phone=req.phone)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    @app.get("/api/admin/leads")
    def list_leads(x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
        _require_admin(x_api_key)
        with session_scope(sessions) as session:
            leads = list(session.scalars(select(Lead).order_by(Lead.id.desc())))
            return {
                "leads": [
                    {
                        "id": ld.id,
                        "phone": ld.phone,
                        "full_name": ld.full_name,
                        "interest": ld.interest,
                        "preferred_window": ld.preferred_window,
                        "status": ld.status,
                        "created_at": ld.created_at.isoformat(),
                    }
                    for ld in leads
                ]
            }

    @app.get("/api/admin/appointments")
    def list_appointments(x_api_key: str | None = Header(default=None)) -> dict[str, Any]:
        _require_admin(x_api_key)
        with session_scope(sessions) as session:
            appts = list(session.scalars(select(Appointment).order_by(Appointment.start_at.asc())))
            items: list[dict[str, Any]] = []
            for a in appts:
                patient = session.get(Patient, a.patient_id)
                items.append(
                    {
                        "id": a.id,
                        "patient_name": patient.full_name if patient else "Unknown",
                        "patient_phone": patient.phone if patient else "",
                        "service_code": a.service_code,
                        "start_at": a.start_at.isoformat(),
                        "start_local": format_local_slot(a.start_at, cfg.clinic_timezone),
                        "status": a.status,
                        "reminder_sent_at": (
                            a.reminder_sent_at.isoformat() if a.reminder_sent_at else None
                        ),
                    }
                )
            return {"appointments": items}

    @app.post("/api/admin/reminders/run", response_model=ReminderRunResult)
    def run_reminders(
        horizon_hours: int = Query(default=48, ge=1, le=168),
        x_api_key: str | None = Header(default=None),
    ) -> ReminderRunResult:
        _require_admin(x_api_key)
        if cfg.automation_paused:
            raise HTTPException(status_code=503, detail="Reminders are paused; nothing was sent")
        return service.run_due_reminders(horizon_hours=horizon_hours)

    return app
