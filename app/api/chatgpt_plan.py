"""Loopback-only settings for the app owner's optional ChatGPT plan."""
import logging
from functools import lru_cache
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse

from app.core.chatgpt_plan import ChatGPTPlanError, ChatGPTPlanSession
from app.core.config import get_settings

LOCAL_ORIGIN = "http://127.0.0.1:8080"
CALLBACK_PATH = "/api/chatgpt-plan/callback"

router = APIRouter(prefix="/api/chatgpt-plan", include_in_schema=False)
logger = logging.getLogger("uvicorn.error")
AUTH_FAILURES = {
    "callback", "state", "token-unreachable", "token-response", "token-code-rejected",
    "token-client-rejected", "token-rejected", "token-fields", "identity", "identity-time",
    "identity-nonce", "key-service", "signing-key", "chatgpt_plan_not_granted",
    "chatgpt_storage_error", "chatgpt_busy", "chatgpt_auth_rate_limited",
}
PRIVATE_HEADERS = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}


@lru_cache
def get_chatgpt_plan_session() -> ChatGPTPlanSession:
    return ChatGPTPlanSession(get_settings().chatgpt_plan_state_file, LOCAL_ORIGIN + CALLBACK_PATH)


def _require_enabled() -> ChatGPTPlanSession:
    settings = get_settings()
    if settings.poe2_ai_provider != "chatgpt_plan" or settings.poe2_bind_address != "127.0.0.1":
        raise HTTPException(404)
    return get_chatgpt_plan_session()


@router.get("/status")
async def status() -> JSONResponse:
    settings = get_settings()
    enabled = settings.poe2_ai_provider == "chatgpt_plan"
    if enabled and settings.poe2_bind_address != "127.0.0.1":
        return JSONResponse({"mode": "configuration_error", "connected": False},
                            headers=PRIVATE_HEADERS)
    return JSONResponse({
        "mode": "chatgpt_plan" if enabled else "api_key",
        "connected": enabled and get_chatgpt_plan_session().connected(),
    }, headers=PRIVATE_HEADERS)


def _finish(result: str, reason: str = "") -> RedirectResponse:
    query = {"chatgpt": result}
    if reason in AUTH_FAILURES:
        query["chatgpt_reason"] = reason
    return RedirectResponse("/?" + urlencode(query), status_code=303, headers=PRIVATE_HEADERS)


def _auth_failed(exc: ChatGPTPlanError) -> RedirectResponse:
    reason = exc.phase or exc.code
    if reason in AUTH_FAILURES:
        # Never log callback URLs, authorization codes, credentials or identity claims.
        logger.warning("ChatGPT sign-in failed: %s", reason)
    return _finish("failed", reason)


@router.post("/start")
async def start() -> RedirectResponse:
    session = _require_enabled()
    try:
        # Keep the authorization URL (and optional ID-token hint) out of JSON and logs.
        return RedirectResponse(session.begin(), status_code=303, headers=PRIVATE_HEADERS)
    except ChatGPTPlanError as exc:
        return _auth_failed(exc)


@router.get("/callback")
async def callback(request: Request) -> RedirectResponse:
    session = _require_enabled()
    query = request.query_params
    if any(len(query.getlist(key)) > 1 for key in ("state", "code", "client_id", "error")):
        return _finish("failed", "callback")
    state, code, client_id = (query.get(key, "") for key in ("state", "code", "client_id"))
    if not state or len(state) > 256 or len(code) > 4096 or len(client_id) > 256:
        return _finish("failed", "callback")
    try:
        if query.get("error"):
            session.cancel(state)
            return _finish("cancelled")
        if not code:
            return _finish("failed", "callback")
        await session.complete(state, code, client_id or None)
        return _finish("connected")
    except ChatGPTPlanError as exc:
        return _auth_failed(exc)


@router.post("/disconnect")
async def disconnect() -> RedirectResponse:
    session = _require_enabled()
    try:
        revoked = await session.disconnect()
    except ChatGPTPlanError as exc:
        return _auth_failed(exc)
    return _finish("disconnected" if revoked else "local-disconnect")
