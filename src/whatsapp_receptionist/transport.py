"""WhatsApp transport protocol with Meta Cloud API and local Simulator implementations."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol
from uuid import uuid4

import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from whatsapp_receptionist.config import Settings
from whatsapp_receptionist.errors import TransportError


def _is_safe_to_resend(exc: BaseException) -> bool:
    """Retry only when Meta did not accept the message, so a patient never gets it twice."""
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in {429, 503}
    return isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout))


@dataclass(frozen=True)
class OutboundResult:
    provider_message_id: str
    transport: str


class WhatsAppTransport(Protocol):
    """Protocol implemented by Meta Cloud API and local Simulator transports."""

    name: str

    def send_text(self, to_phone: str, body: str) -> OutboundResult:
        """Send a free-form WhatsApp text message (only valid inside 24h window)."""
        ...

    def send_template(
        self,
        to_phone: str,
        template_name: str,
        parameters: list[str],
        language_code: str = "en_US",
    ) -> OutboundResult:
        """Send an approved Meta template message (allowed outside 24h window)."""
        ...


class SimulatorTransport:
    """In-process transport for local browser simulation and automated tests."""

    name = "simulator"

    def __init__(self) -> None:
        self.sent_events: list[dict[str, Any]] = []

    def send_text(self, to_phone: str, body: str) -> OutboundResult:
        msg_id = f"sim_{uuid4().hex[:16]}"
        self.sent_events.append({"id": msg_id, "to": to_phone, "type": "text", "body": body})
        return OutboundResult(provider_message_id=msg_id, transport=self.name)

    def send_template(
        self,
        to_phone: str,
        template_name: str,
        parameters: list[str],
        language_code: str = "en_US",
    ) -> OutboundResult:
        msg_id = f"sim_tpl_{uuid4().hex[:16]}"
        self.sent_events.append(
            {
                "id": msg_id,
                "to": to_phone,
                "type": "template",
                "template_name": template_name,
                "parameters": parameters,
                "language_code": language_code,
            }
        )
        return OutboundResult(provider_message_id=msg_id, transport=self.name)


class MetaCloudTransport:
    """Meta WhatsApp Cloud API Graph endpoint transport with bounded retries."""

    name = "meta"

    def __init__(
        self,
        access_token: str,
        phone_number_id: str,
        api_version: str = "v21.0",
        client: httpx.Client | None = None,
    ) -> None:
        if not access_token or not phone_number_id:
            raise TransportError(
                "WHATSAPP_ACCESS_TOKEN and WHATSAPP_PHONE_NUMBER_ID are required "
                "for meta transport."
            )
        self._access_token = access_token
        self._url = f"https://graph.facebook.com/{api_version}/{phone_number_id}/messages"
        self._client = client or httpx.Client(timeout=10.0)

    def send_text(self, to_phone: str, body: str) -> OutboundResult:
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to_phone.lstrip("+"),
            "type": "text",
            "text": {"preview_url": False, "body": body},
        }
        return self._post(payload)

    def send_template(
        self,
        to_phone: str,
        template_name: str,
        parameters: list[str],
        language_code: str = "en_US",
    ) -> OutboundResult:
        payload: dict[str, Any] = {
            "messaging_product": "whatsapp",
            "to": to_phone.lstrip("+"),
            "type": "template",
            "template": {
                "name": template_name,
                "language": {"code": language_code},
                "components": [
                    {
                        "type": "body",
                        "parameters": [{"type": "text", "text": p} for p in parameters],
                    }
                ],
            },
        }
        return self._post(payload)

    @retry(
        retry=retry_if_exception(_is_safe_to_resend),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=0.5, min=0.5, max=4.0),
        reraise=True,
    )
    def _send(self, payload: dict[str, Any]) -> dict[str, Any]:
        resp = self._client.post(
            self._url,
            headers={"Authorization": f"Bearer {self._access_token}"},
            json=payload,
        )
        resp.raise_for_status()
        data: dict[str, Any] = resp.json()
        return data

    def _post(self, payload: dict[str, Any]) -> OutboundResult:
        try:
            data = self._send(payload)
            messages = data.get("messages", [])
            msg_id = str(messages[0]["id"]) if messages else f"meta_{uuid4().hex[:12]}"
            return OutboundResult(provider_message_id=msg_id, transport=self.name)
        except httpx.HTTPError as exc:
            raise TransportError(f"Meta Graph API request failed: {exc}") from exc


def build_transport(settings: Settings) -> WhatsAppTransport:
    """Instantiate the configured WhatsApp transport."""
    if settings.whatsapp_transport == "meta":
        return MetaCloudTransport(
            access_token=settings.whatsapp_access_token.get_secret_value(),
            phone_number_id=settings.whatsapp_phone_number_id,
            api_version=settings.whatsapp_graph_api_version,
        )
    return SimulatorTransport()
