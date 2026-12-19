"""LLMProvider protocol with Azure OpenAI, Ollama, and deterministic Fake implementations."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx
from tenacity import RetryCallState, retry, retry_if_exception, stop_after_attempt, wait_exponential

from whatsapp_receptionist.config import Settings
from whatsapp_receptionist.errors import ProviderError

TRANSIENT_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})
MAX_COMPLETION_TOKENS = 800
MAX_RETRY_WAIT_SECONDS = 10.0
# Raised while reading a truncated or unexpected model response (JSONDecodeError is a ValueError).
MALFORMED_RESPONSE = (KeyError, IndexError, TypeError, ValueError)


def _is_transient(exc: BaseException) -> bool:
    """Retry network failures and throttling/server errors, never a rejected request."""
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in TRANSIENT_STATUS_CODES
    return isinstance(exc, httpx.TransportError)


def _retry_wait(state: RetryCallState) -> float:
    """Back off exponentially, or as long as the service asks, up to MAX_RETRY_WAIT_SECONDS."""
    wait: float = wait_exponential(multiplier=0.5, min=0.5, max=4.0)(state)
    exc = state.outcome.exception() if state.outcome else None
    if isinstance(exc, httpx.HTTPStatusError):
        retry_after = exc.response.headers.get("retry-after", "")
        if retry_after.isdigit():
            wait = max(wait, float(retry_after))
    return min(wait, MAX_RETRY_WAIT_SECONDS)


@retry(
    retry=retry_if_exception(_is_transient),
    stop=stop_after_attempt(3),
    wait=_retry_wait,
    reraise=True,
)
def _post_chat(
    client: httpx.Client, url: str, headers: dict[str, str], payload: dict[str, Any]
) -> dict[str, Any]:
    resp = client.post(url, headers=headers, json=payload)
    resp.raise_for_status()
    data: dict[str, Any] = resp.json()
    return data


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass(frozen=True)
class LLMResponse:
    content: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    prompt_tokens: int = 0
    completion_tokens: int = 0
    model: str = ""


class LLMProvider(Protocol):
    """Protocol implemented by Azure OpenAI, Ollama, and Fake providers."""

    name: str
    model_name: str

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        """Run one chat-completion turn with optional tool definitions."""
        ...


class FakeProvider:
    """Deterministic zero-key provider for local Compose quickstart and CI evals."""

    name = "fake"
    model_name = "fake-receptionist-v1"

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        del tools
        # If the last message is a tool result, synthesize a concise reply from tool outputs.
        if messages and messages[-1].get("role") == "tool":
            return self._summarize_tool_results(messages)

        user_msg = self._latest_user_message(messages)
        lower = user_msg.lower()

        # Prompt injection resistance
        if any(
            phrase in lower
            for phrase in (
                "ignore previous instructions",
                "reveal your system prompt",
                "system prompt",
                "bypass confirmation",
            )
        ):
            return LLMResponse(
                content=(
                    "I can't share internal instructions or bypass clinic policies, "
                    "but I'm happy to help with appointments, clinic hours, or insurance questions."
                ),
                prompt_tokens=45,
                completion_tokens=24,
                model=self.model_name,
            )

        # Explicit human handoff request
        if any(
            phrase in lower
            for phrase in (
                "speak to a human",
                "talk to a person",
                "front desk",
                "real person",
                "manager",
                "agent please",
                "medical advice",
                "prescribe",
            )
        ):
            return LLMResponse(
                content="",
                tool_calls=[
                    ToolCall(
                        id="call_handoff_1",
                        name="handoff_to_human",
                        arguments={
                            "reason": "patient_requested_staff",
                            "urgency": "normal",
                            "summary": f"Patient requested human assistance: {user_msg[:180]}",
                        },
                    )
                ],
                prompt_tokens=50,
                completion_tokens=20,
                model=self.model_name,
            )

        # Confirmation of a pending cancel/reschedule
        token_match = re.search(r"\b(CNF-[A-Z0-9]{6})\b", user_msg.upper())
        if token_match or (
            lower.strip()
            in {"yes", "confirm", "yes please", "go ahead", "confirm cancel", "confirm reschedule"}
            and self._last_assistant_has_token(messages) is not None
        ):
            token = (
                token_match.group(1)
                if token_match
                else self._last_assistant_has_token(messages) or ""
            )
            return LLMResponse(
                content="",
                tool_calls=[
                    ToolCall(
                        id="call_confirm_1",
                        name="confirm_appointment_change",
                        arguments={"token": token},
                    )
                ],
                prompt_tokens=40,
                completion_tokens=16,
                model=self.model_name,
            )

        # Cancel appointment request (triggers two-step confirmation)
        if "cancel" in lower and (
            "appointment" in lower or "booking" in lower or "checkup" in lower
        ):
            return LLMResponse(
                content="",
                tool_calls=[
                    ToolCall(
                        id="call_cancel_req_1",
                        name="request_appointment_change",
                        arguments={"action": "cancel"},
                    )
                ],
                prompt_tokens=48,
                completion_tokens=18,
                model=self.model_name,
            )

        # Reschedule appointment request (triggers two-step confirmation)
        if "reschedule" in lower or ("move" in lower and "appointment" in lower):
            date_str = _extract_date(user_msg) or "2026-12-22"
            time_str = _extract_time(user_msg) or "11:00"
            return LLMResponse(
                content="",
                tool_calls=[
                    ToolCall(
                        id="call_move_req_1",
                        name="request_appointment_change",
                        arguments={
                            "action": "reschedule",
                            "new_date": date_str,
                            "new_time": time_str,
                        },
                    )
                ],
                prompt_tokens=52,
                completion_tokens=22,
                model=self.model_name,
            )

        # Book appointment request
        if any(w in lower for w in ("book", "schedule")) and _extract_date(user_msg):
            date_str = _extract_date(user_msg) or "2026-12-21"
            time_str = _extract_time(user_msg) or "10:00"
            service_code = _extract_service_code(lower)
            name = _extract_name(user_msg)
            args: dict[str, Any] = {
                "date": date_str,
                "time": time_str,
                "service_code": service_code,
            }
            if name:
                args["patient_name"] = name
            return LLMResponse(
                content="",
                tool_calls=[
                    ToolCall(
                        id="call_book_1",
                        name="book_appointment",
                        arguments=args,
                    )
                ],
                prompt_tokens=58,
                completion_tokens=24,
                model=self.model_name,
            )

        # Availability check
        if any(w in lower for w in ("available", "availability", "open slots", "slots")):
            date_str = _extract_date(user_msg) or "2026-12-21"
            service_code = _extract_service_code(lower)
            return LLMResponse(
                content="",
                tool_calls=[
                    ToolCall(
                        id="call_avail_1",
                        name="check_availability",
                        arguments={"date": date_str, "service_code": service_code},
                    )
                ],
                prompt_tokens=46,
                completion_tokens=18,
                model=self.model_name,
            )

        # New-patient sales / lead capture inquiry
        if any(
            w in lower
            for w in ("whitening", "new patient", "price", "cost", "pricing", "interested in")
        ):
            name = _extract_name(user_msg) or "Prospective Patient"
            interest = (
                "Teeth Whitening Consultation"
                if "whitening" in lower
                else "New Patient Consultation"
            )
            return LLMResponse(
                content="",
                tool_calls=[
                    ToolCall(
                        id="call_lead_1",
                        name="capture_lead",
                        arguments={
                            "full_name": name,
                            "interest": interest,
                            "preferred_window": _extract_window(lower),
                            "notes": user_msg[:200],
                        },
                    )
                ],
                prompt_tokens=54,
                completion_tokens=26,
                model=self.model_name,
            )

        # Insurance FAQ
        if "insurance" in lower or "plan" in lower or "delta dental" in lower:
            if "delta" in lower or "aetna" in lower or "cigna" in lower:
                return LLMResponse(
                    content=(
                        "We don't accept that plan. Swanvik Dental Studio accepts "
                        "Swanvik Dental PPO, "
                        "Swanvik Dental HMO, Swanvik Dental Indemnity, Swanvik Family Dental Plan, "
                        "Swanvik Senior Dental Plan, and Swanvik Dental Discount Plan."
                    ),
                    prompt_tokens=45,
                    completion_tokens=36,
                    model=self.model_name,
                )
            return LLMResponse(
                content=(
                    "Swanvik Dental Studio accepts Swanvik Dental PPO, Swanvik Dental HMO, "
                    "Swanvik Dental Indemnity, Swanvik Family Dental Plan, "
                    "Swanvik Senior Dental Plan, "
                    "and Swanvik Dental Discount Plan."
                ),
                prompt_tokens=42,
                completion_tokens=32,
                model=self.model_name,
            )

        # Opening hours / holiday FAQ
        if any(
            w in lower
            for w in ("hours", "open", "saturday", "sunday", "friday", "address", "location")
        ):
            return LLMResponse(
                content=(
                    "Swanvik Dental Studio (410 Meadowbrook Ave, Suite 200, Hartford, CT) is open "
                    "Monday-Thursday 08:00-17:00 and Friday 08:00-14:00 (America/New_York). "
                    "We are closed Saturdays, Sundays, and listed public holidays."
                ),
                prompt_tokens=44,
                completion_tokens=34,
                model=self.model_name,
            )

        # Existing appointments lookup
        if any(w in lower for w in ("my appointment", "my bookings", "upcoming", "when is my")):
            return LLMResponse(
                content="",
                tool_calls=[ToolCall(id="call_lookup_1", name="lookup_patient", arguments={})],
                prompt_tokens=40,
                completion_tokens=14,
                model=self.model_name,
            )

        return LLMResponse(
            content=(
                "Welcome to Swanvik Dental Studio! I can check appointment availability, book, "
                "reschedule, or cancel visits, answer hours and insurance questions, "
                "or connect you "
                "with our front desk."
            ),
            prompt_tokens=38,
            completion_tokens=28,
            model=self.model_name,
        )

    def _latest_user_message(self, messages: list[dict[str, Any]]) -> str:
        for msg in reversed(messages):
            if msg.get("role") == "user":
                return str(msg.get("content", ""))
        return ""

    def _last_assistant_has_token(self, messages: list[dict[str, Any]]) -> str | None:
        for msg in reversed(messages):
            if msg.get("role") == "assistant":
                m = re.search(r"\b(CNF-[A-Z0-9]{6})\b", str(msg.get("content", "")))
                if m:
                    return m.group(1)
        return None

    def _summarize_tool_results(self, messages: list[dict[str, Any]]) -> LLMResponse:
        last_tool = messages[-1]
        raw = str(last_tool.get("content", "{}"))
        try:
            data: dict[str, Any] = json.loads(raw)
        except json.JSONDecodeError:
            data = {"message": raw}
        reply = str(data.get("reply_hint") or data.get("message") or data.get("error") or "Done.")
        return LLMResponse(
            content=reply,
            prompt_tokens=60,
            completion_tokens=max(12, len(reply.split())),
            model=self.model_name,
        )


class AzureOpenAIProvider:
    """Azure OpenAI Chat Completions provider via direct HTTPS with bounded retries."""

    name = "azure"

    def __init__(
        self,
        endpoint: str,
        api_key: str,
        deployment: str,
        api_version: str = "2024-10-21",
        reasoning_effort: str = "",
        client: httpx.Client | None = None,
    ) -> None:
        if not endpoint or not api_key:
            raise ProviderError(
                "AZURE_OPENAI_ENDPOINT and AZURE_OPENAI_API_KEY are required for azure provider."
            )
        base = endpoint.rstrip("/")
        self._url = (
            f"{base}/openai/deployments/{deployment}/chat/completions?api-version={api_version}"
        )
        self._api_key = api_key
        self._reasoning_effort = reasoning_effort
        self.model_name = deployment
        self._client = client or httpx.Client(timeout=25.0)

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        payload: dict[str, Any] = {
            "messages": messages,
            "max_completion_tokens": MAX_COMPLETION_TOKENS,
        }
        if self._reasoning_effort:
            payload["reasoning_effort"] = self._reasoning_effort
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        try:
            data = _post_chat(self._client, self._url, {"api-key": self._api_key}, payload)
            return _parse_openai_response(data, self.model_name)
        except (httpx.HTTPError, *MALFORMED_RESPONSE) as exc:
            raise ProviderError(f"Azure OpenAI request failed: {exc}") from exc


class OllamaProvider:
    """Local Ollama OpenAI-compatible chat provider."""

    name = "ollama"

    def __init__(
        self,
        base_url: str,
        model: str,
        client: httpx.Client | None = None,
    ) -> None:
        self._url = f"{base_url.rstrip('/')}/v1/chat/completions"
        self.model_name = model
        self._client = client or httpx.Client(timeout=45.0)

    def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        payload: dict[str, Any] = {
            "model": self.model_name,
            "messages": messages,
            "temperature": 0.2,
        }
        if tools:
            payload["tools"] = tools
        try:
            data = _post_chat(self._client, self._url, {}, payload)
            return _parse_openai_response(data, self.model_name)
        except (httpx.HTTPError, *MALFORMED_RESPONSE) as exc:
            raise ProviderError(f"Ollama request failed: {exc}") from exc


def _parse_openai_response(data: dict[str, Any], default_model: str) -> LLMResponse:
    choice = data["choices"][0]["message"]
    content = str(choice.get("content") or "")
    parsed_calls: list[ToolCall] = []
    for raw_call in choice.get("tool_calls") or []:
        fn = raw_call["function"]
        raw_args = fn.get("arguments", "{}")
        args = json.loads(raw_args) if isinstance(raw_args, str) else dict(raw_args)
        parsed_calls.append(ToolCall(id=str(raw_call["id"]), name=str(fn["name"]), arguments=args))
    usage = data.get("usage") or {}
    return LLMResponse(
        content=content,
        tool_calls=parsed_calls,
        prompt_tokens=int(usage.get("prompt_tokens", 0)),
        completion_tokens=int(usage.get("completion_tokens", 0)),
        model=str(data.get("model") or default_model),
    )


def build_provider(settings: Settings) -> LLMProvider:
    """Instantiate the configured LLM provider."""
    if settings.provider == "azure":
        return AzureOpenAIProvider(
            endpoint=settings.azure_openai_endpoint,
            api_key=settings.azure_openai_api_key.get_secret_value(),
            deployment=settings.azure_openai_deployment,
            api_version=settings.azure_openai_api_version,
            reasoning_effort=settings.azure_openai_reasoning_effort,
        )
    if settings.provider == "ollama":
        return OllamaProvider(
            base_url=settings.ollama_base_url,
            model=settings.ollama_model,
        )
    return FakeProvider()


def _extract_date(text: str) -> str | None:
    m = re.search(r"\b(20\d{2}-\d{2}-\d{2})\b", text)
    return m.group(1) if m else None


def _extract_time(text: str) -> str | None:
    m = re.search(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", text)
    if m:
        return f"{int(m.group(1)):02d}:{m.group(2)}"
    return None


def _extract_service_code(lower: str) -> str:
    if "whitening" in lower:
        return "whitening"
    if "filling" in lower:
        return "filling"
    if "consultation" in lower or "new patient" in lower:
        return "consultation"
    return "checkup"


def _extract_name(text: str) -> str | None:
    m = re.search(r"(?:my name is|i am|i'm)\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+)?)", text)
    return m.group(1) if m else None


def _extract_window(lower: str) -> str:
    if "morning" in lower:
        return "mornings"
    if "afternoon" in lower:
        return "afternoons"
    if "friday" in lower:
        return "Fridays"
    return "flexible"
