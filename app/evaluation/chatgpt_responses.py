"""Responses adapter for authorized Sign in with ChatGPT plan usage.

Only the public API is used. It is intentionally not an OpenAI API-key client,
does not read Codex credentials, follow redirects, or retry inference.
"""

import asyncio
import hashlib
import json
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any, TypeVar

import httpx
from openai import pydantic_function_tool
from pydantic import BaseModel, ValidationError

from app.core.chatgpt_plan import ChatGPTPlanError
from app.evaluation.provider import EvaluationProviderError

_MODELS_URL = "https://api.openai.com/v1/models"
_RESPONSES_URL = "https://api.openai.com/v1/responses"
_MAX_STREAM = 2_000_000
_MAX_JSON_BODY = 350_000
_MAX_CATALOG_AGE = 300
_PREFERRED_MODELS = ("gpt-6.2-sol", "gpt-6.1-sol")
_MODEL_SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,119}\Z")
_TOKEN = re.compile(r"[!-~]{1,16384}\Z")
_REQUEST_ID = re.compile(r"req_[A-Za-z0-9_-]{1,96}\Z")
_Model = TypeVar("_Model", bound=BaseModel)


class ChatGPTResponseUsage(BaseModel):
    input_tokens: int | None = None
    output_tokens: int | None = None


class ChatGPTResponse(BaseModel):
    output_parsed: Any
    model: str
    usage: ChatGPTResponseUsage | None = None


def _invalid_response() -> EvaluationProviderError:
    return EvaluationProviderError(
        "invalid_provider_response", "ChatGPT lieferte keine vollständige, gültige Antwort."
    )


def _safe_dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


_KNOWN_ERRORS: dict[str, tuple[int, str]] = {
    "subscription_sharing_user_not_eligible": (
        403, "Dieses ChatGPT-Konto oder der Workspace darf die Abo-Nutzung nicht freigeben.",
    ),
    "subscription_sharing_usage_limit_exceeded": (
        429, "Das ChatGPT-Nutzungslimit für diese App ist erreicht. Prüfe deinen Nutzungsstatus "
        "unter https://chatgpt.com/settings/usage.",
    ),
    "subscription_sharing_usage_unavailable": (
        503, "Die ChatGPT-Nutzung konnte gerade nicht geprüft werden. Versuche es später erneut.",
    ),
    "subscription_sharing_unsupported_capability": (
        400, "Dieses Modell oder die angeforderte Funktion wird bei ChatGPT-Abo-Nutzung "
        "nicht unterstützt.",
    ),
    "subscription_sharing_route_not_supported": (
        403, "Die ChatGPT-Abo-Nutzung ist für diese Integration nicht freigegeben.",
    ),
    "subscription_sharing_invalid_user": (
        401, "ChatGPT konnte das verbundene Konto nicht bestätigen. Prüfe die Verbindung.",
    ),
    "chatpass_v2_scope_not_authorized": (
        403, "Die Verbindung erlaubt keine Nutzung des ChatGPT-Abos für diese App.",
    ),
    "chatpass_v2_invalid_authorization_context": (
        403, "Die Freigabe zur ChatGPT-Abo-Nutzung ist für diese App ungültig.",
    ),
    "subscription_sharing_user_unavailable": (
        503, "Die Informationen zum ChatGPT-Konto sind vorübergehend nicht verfügbar.",
    ),
    "model_not_found": (404, "Das gewählte Modell ist für dieses ChatGPT-Konto nicht verfügbar."),
    "rate_limit_exceeded": (
        429, "Ein ChatGPT-Ratenlimit ist erreicht. Prüfe https://chatgpt.com/settings/usage.",
    ),
}


class ChatGPTResponsesError(EvaluationProviderError):
    """Client-safe error plus a validated request ID for support diagnostics."""

    def __init__(
        self, code: str, message: str, status_code: int, request_id: str | None,
    ) -> None:
        super().__init__(code, message, status_code)
        self.request_id = request_id if request_id and _REQUEST_ID.fullmatch(request_id) else None


def _remote_error(
    body: dict[str, Any], status: int | None, request_id: str | None,
) -> ChatGPTResponsesError:
    error = _safe_dict(body.get("error"))
    code = error.get("code")
    if isinstance(code, str) and code in _KNOWN_ERRORS:
        expected_status, message = _KNOWN_ERRORS[code]
        if code == "subscription_sharing_unsupported_capability" and error.get("param") == "model":
            message = "Das gewählte Modell ist für diese ChatGPT-Verbindung nicht verfügbar."
        return ChatGPTResponsesError(code, message, status or expected_status, request_id)
    fallback = {
        401: ("chatgpt_connection_invalid", "ChatGPT hat die Verbindung nicht akzeptiert. Prüfe, "
              "ob das Konto verbunden und für die Abo-Nutzung freigegeben ist."),
        403: ("chatgpt_not_allowed", "ChatGPT hat die Abo-Nutzung für diese Verbindung nicht erlaubt."),
        404: ("chatgpt_model_unavailable", "Das gewählte ChatGPT-Modell ist nicht verfügbar."),
        429: ("provider_rate_limited", "Ein ChatGPT-Nutzungslimit wurde erreicht. Prüfe "
              "https://chatgpt.com/settings/usage."),
        503: ("chatgpt_unavailable", "Die ChatGPT-Abo-Nutzung ist vorübergehend nicht verfügbar."),
    }
    mapped, message = fallback.get(status, (
        "provider_unavailable", "Die ChatGPT-Bewertung konnte nicht ausgeführt werden.",
    ))
    safe_status = status if status is not None and 400 <= status <= 599 else 502
    return ChatGPTResponsesError(mapped, message, safe_status, request_id)


def _identity_encoding(response: httpx.Response) -> bool:
    return response.headers.get("content-encoding", "").lower() in {"", "identity"}


async def _json_body(response: httpx.Response) -> dict[str, Any]:
    if not _identity_encoding(response):
        return {}
    data = bytearray()
    async for chunk in response.aiter_bytes():
        if len(data) + len(chunk) > _MAX_JSON_BODY:
            return {}
        data.extend(chunk)
    try:
        return _safe_dict(json.loads(data))
    except (ValueError, RecursionError):
        return {}


async def _sse_data(response: httpx.Response) -> AsyncIterator[bytes]:
    buffer = bytearray()
    fields: list[bytes] = []
    consumed = 0
    first = True
    scanned = 0
    async for chunk in response.aiter_bytes():
        consumed += len(chunk)
        if consumed > _MAX_STREAM:
            raise _invalid_response()
        buffer.extend(chunk)
        start = 0
        while (end := buffer.find(b"\n", max(start, scanned))) != -1:
            line = bytes(buffer[start:end]).removesuffix(b"\r")
            start = end + 1
            if first:
                line = line.removeprefix(b"\xef\xbb\xbf")
                first = False
            if not line:
                if fields:
                    yield b"\n".join(fields)
                    fields = []
                continue
            field, _, value = line.partition(b":")
            if field == b"data":
                fields.append(value.removeprefix(b" "))
        if start:
            del buffer[:start]
        scanned = len(buffer)
    # An event is only dispatched after its blank delimiter.


def _parse_answer(
    data: dict[str, Any], *, text_format: type[_Model], model: str,
    streamed: dict[tuple[int, int], list[str]], refused: bool,
) -> ChatGPTResponse:
    texts = []
    status = data.get("status")
    if status is not None and status != "completed":
        raise _invalid_response()
    output = data.get("output")
    if isinstance(output, list):
        for item in output:
            parts = _safe_dict(item).get("content")
            if not isinstance(parts, list):
                continue
            for value in parts:
                part = _safe_dict(value)
                if part.get("type") == "refusal":
                    refused = True
                if part.get("type") == "output_text" and isinstance(part.get("text"), str):
                    texts.append(part["text"])
    if refused:
        raise EvaluationProviderError("provider_refusal", "ChatGPT hat die Bewertung abgelehnt.")
    if not texts:
        texts = ["".join(streamed[key]) for key in sorted(streamed)]
    try:
        parsed = text_format.model_validate_json("".join(texts))
    except (ValidationError, ValueError, RecursionError):
        raise _invalid_response() from None
    usage = _safe_dict(data.get("usage"))
    raw_model = data.get("model")
    return ChatGPTResponse(
        output_parsed=parsed,
        model=raw_model if isinstance(raw_model, str) and _MODEL_SLUG.fullmatch(raw_model) else model,
        usage=ChatGPTResponseUsage(
            input_tokens=_count(usage.get("input_tokens")),
            output_tokens=_count(usage.get("output_tokens")),
        ) if usage else None,
    )


def _count(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


async def _read_answer(
    response: httpx.Response, *, text_format: type[_Model], model: str,
) -> ChatGPTResponse:
    media_type = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if media_type != "text/event-stream" or not _identity_encoding(response):
        raise _invalid_response()
    fragments: dict[tuple[int, int], list[str]] = {}
    refused = False
    async for data in _sse_data(response):
        if data == b"[DONE]":
            break
        try:
            event = _safe_dict(json.loads(data))
        except (ValueError, RecursionError):
            raise _invalid_response() from None
        kind = event.get("type")
        if kind == "response.output_text.delta":
            indexes = (_count(event.get("output_index", 0)), _count(event.get("content_index", 0)))
            if isinstance(event.get("delta"), str) and indexes[0] is not None and indexes[1] is not None:
                fragments.setdefault((indexes[0], indexes[1]), []).append(event["delta"])
        elif kind in ("response.refusal.delta", "response.refusal.done"):
            refused = True
        elif kind == "response.completed":
            completed = event.get("response")
            if not isinstance(completed, dict):
                raise _invalid_response()
            return _parse_answer(
                completed, text_format=text_format, model=model, streamed=fragments, refused=refused,
            )
        elif kind in ("error", "response.failed"):
            failure = _safe_dict(event.get("response"))
            if not failure:
                failure = {"error": event.get("error") or event}
            raise _remote_error(failure, None, response.headers.get("x-request-id"))
        elif kind == "response.incomplete":
            raise _invalid_response()
    raise _invalid_response()


class ChatGPTResponsesClient:
    """A narrow async subset of AsyncOpenAI.responses.parse for this app."""

    def __init__(
        self, token_supplier: Callable[[], Awaitable[str]], *, timeout: float,
        model: str = "", transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.responses = self
        self._token_supplier = token_supplier
        self._timeout = timeout
        self._model = model.strip()
        self._transport = transport
        self._catalog: tuple[bytes, float, str] | None = None

    async def _select_model(self, client: httpx.AsyncClient, token: str) -> str:
        if self._model:
            if not _MODEL_SLUG.fullmatch(self._model):
                raise EvaluationProviderError(
                    "chatgpt_model_invalid", "Das ChatGPT-Modell ist ungültig konfiguriert.", 503,
                )
            return self._model

        identity = hashlib.sha256(token.encode("ascii")).digest()
        if self._catalog and self._catalog[0] == identity and self._catalog[1] > time.monotonic():
            return self._catalog[2]

        async with client.stream("GET", _MODELS_URL) as response:
            payload = await _json_body(response)
            if not response.is_success:
                raise _remote_error(payload, response.status_code, response.headers.get("x-request-id"))
        models = payload.get("models")
        allowed = []
        if isinstance(models, list):
            for value in models:
                entry = _safe_dict(value)
                slug = entry.get("slug")
                if entry.get("visibility") == "list" and isinstance(slug, str) and _MODEL_SLUG.fullmatch(slug):
                    allowed.append(slug)
        # Prefer the two documented plan-use text models where eligible. Otherwise
        # keep the catalog's order, without selecting a specialist/image model.
        choice = next((name for name in _PREFERRED_MODELS if name in allowed), None)
        if choice is None:
            choice = next((name for name in allowed if name.startswith("gpt-") and not any(
                category in name for category in ("image", "audio", "realtime", "transcribe")
            )), None)
        if choice is None:
            raise EvaluationProviderError(
                "chatgpt_model_unavailable", "Für dieses ChatGPT-Konto ist kein geeignetes "
                "Textmodell freigegeben.", 503,
            )
        self._catalog = (identity, time.monotonic() + _MAX_CATALOG_AGE, choice)
        return choice

    async def parse(
        self, *, model: str, instructions: str, input: list[dict[str, Any]],
        text_format: type[_Model], reasoning: dict[str, Any] | None = None,
        max_output_tokens: int | None = None, store: bool = False,
    ) -> ChatGPTResponse:
        # Legacy caller arguments are accepted, but only the selected account's
        # allowed model and the plan-compatible parameters are sent to the server.
        del model, max_output_tokens, store
        schema = pydantic_function_tool(text_format)["function"]
        text = {
            "format": {
                "type": "json_schema", "name": schema["name"],
                "strict": True, "schema": schema["parameters"],
            },
        }
        messages = [
            {**message, "role": "developer"} if message.get("role") == "system" else message
            for message in input
        ]
        payload = {"instructions": instructions, "input": messages, "text": text,
                   "store": False, "stream": True}
        if reasoning is not None:
            payload["reasoning"] = {"effort": reasoning.get("effort", "low")}

        try:
            async with asyncio.timeout(self._timeout):
                token = await self._token_supplier()
                if not isinstance(token, str) or not _TOKEN.fullmatch(token):
                    raise EvaluationProviderError(
                        "chatgpt_not_connected", "Bitte zuerst mit ChatGPT verbinden.", 401,
                    )
                async with httpx.AsyncClient(
                    transport=self._transport, timeout=self._timeout, follow_redirects=False,
                    trust_env=False, headers={
                        "Authorization": f"Bearer {token}", "Accept-Encoding": "identity",
                    },
                ) as client:
                    selected = await self._select_model(client, token)
                    async with client.stream(
                        "POST", _RESPONSES_URL, json={**payload, "model": selected},
                        headers={"Accept": "text/event-stream"},
                    ) as response:
                        if not response.is_success:
                            error = _remote_error(
                                await _json_body(response), response.status_code,
                                response.headers.get("x-request-id"),
                            )
                            if error.code in {
                                "chatgpt_model_unavailable", "model_not_found",
                                "subscription_sharing_unsupported_capability",
                            }:
                                self._catalog = None
                            raise error
                        return await _read_answer(response, text_format=text_format, model=selected)
        except EvaluationProviderError:
            raise
        except ChatGPTPlanError as error:
            raise EvaluationProviderError(error.code, error.public_message, error.status_code) from None
        except (TimeoutError, httpx.TimeoutException):
            raise EvaluationProviderError(
                "provider_timeout", "Die ChatGPT-Bewertung hat zu lange gedauert.", 504,
            ) from None
        except Exception:
            # No upstream diagnostic, request URL or token supplier internals escape.
            raise EvaluationProviderError(
                "provider_unavailable", "Die ChatGPT-Bewertung ist derzeit nicht verfügbar.", 502,
            ) from None
