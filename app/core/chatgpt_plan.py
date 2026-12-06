"""Private, single-account OpenAI plan-usage OAuth for the loopback installation."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import stat
import tempfile
import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from time import monotonic, time
from typing import Any
from urllib.parse import urlencode, urlsplit

import httpx
import jwt

try:
    import fcntl
except ImportError:  # Linux app containers support the cross-process lock.
    fcntl = None  # type: ignore[assignment]

ISSUER = "https://auth.openai.com"
AUTHORIZE = ISSUER + "/api/accounts/authorize"
TOKEN = ISSUER + "/api/accounts/oauth/token"
DISCOVERY = ISSUER + "/.well-known/openid-configuration"
JWKS = ISSUER + "/.well-known/jwks.json"
REVOKE = ISSUER + "/api/accounts/oauth/revoke"
RESOURCE = "https://api.openai.com/v1"
FIRST_CLIENT = "dynamic_agent_client"
REQUIRED_SCOPES = frozenset({"offline_access", "resource.invoke", "chatgpt.tokens.use.direct"})
AUTH_SCOPES = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
CLIENT_RE = re.compile(r"[A-Za-z0-9._~-]{1,256}\Z")
STATE_RE = re.compile(r"[A-Za-z0-9_-]{43}\Z")
MAX_BYTES = 192_000


class ChatGPTPlanError(Exception):
    def __init__(
        self, code: str, public_message: str, status_code: int = 400, *, phase: str = ""
    ) -> None:
        super().__init__(public_message)
        self.code = code
        self.public_message = public_message
        self.status_code = status_code
        self.phase = phase


@dataclass(frozen=True, repr=False)
class _Attempt:
    state: str
    nonce: str
    verifier: str
    started: float
    client_id: str | None
    subject: str | None
    generation: int


def _storage_error() -> ChatGPTPlanError:
    return ChatGPTPlanError(
        "chatgpt_storage_error", "Der geschützte ChatGPT-Speicher ist nicht verfügbar.", 503
    )


def _invalid_oauth(phase: str = "callback") -> ChatGPTPlanError:
    return ChatGPTPlanError(
        "chatgpt_invalid_oauth", "Die ChatGPT-Anmeldung konnte nicht bestätigt werden. "
        "Bitte erneut anmelden.", phase=phase,
    )


def _no_plan_scopes() -> ChatGPTPlanError:
    return ChatGPTPlanError(
        "chatgpt_plan_not_granted", "ChatGPT-Plan-Nutzung wurde nicht freigegeben. "
        "Bitte erteile den Zugriff bei der Anmeldung.", 403
    )


def _reauthorize() -> ChatGPTPlanError:
    return ChatGPTPlanError(
        "chatgpt_login_required", "Bitte zuerst mit ChatGPT anmelden.", 401
    )


def _provider_error(phase: str = "provider") -> ChatGPTPlanError:
    return ChatGPTPlanError(
        "chatgpt_auth_unavailable", "Die ChatGPT-Anmeldung ist gerade nicht erreichbar.", 503,
        phase=phase,
    )


def _secret(value: object, max_len: int = 24_000) -> bool:
    return (
        isinstance(value, str) and 1 <= len(value) <= max_len
        and value.isascii() and all(33 <= ord(c) <= 126 for c in value)
    )


def _client_id(value: object) -> bool:
    return isinstance(value, str) and value != FIRST_CLIENT and bool(CLIENT_RE.fullmatch(value))


def _verified_descriptor(fd: int) -> None:
    meta = os.fstat(fd)
    if (
        not stat.S_ISREG(meta.st_mode) or stat.S_IMODE(meta.st_mode) != 0o600
        or meta.st_uid != os.geteuid() or meta.st_nlink != 1
    ):
        raise _storage_error()


class ChatGPTPlanSession:
    def __init__(
        self, path: Path, redirect_uri: str, *, transport: httpx.AsyncBaseTransport | None = None
    ) -> None:
        try:
            uri = urlsplit(redirect_uri)
            valid_uri = (
                uri.scheme == "http" and uri.hostname == "127.0.0.1" and uri.port
                and uri.netloc == f"127.0.0.1:{uri.port}"
                and uri.path.startswith("/") and uri.path != "/" and not uri.query
                and not uri.fragment and not uri.username and not uri.password
                and redirect_uri == f"http://{uri.netloc}{uri.path}"
            )
        except ValueError:
            valid_uri = False
        if not valid_uri:
            raise ChatGPTPlanError(
                "chatgpt_invalid_callback",
                "ChatGPT-Anmeldung benötigt eine feste HTTP-Callback-Adresse auf 127.0.0.1.",
            )
        self.path = Path(path)
        self._lock_path = self.path.with_name(self.path.name + ".lock")
        self.redirect_uri = redirect_uri
        self._attempt: _Attempt | None = None
        self._generation = 0
        self._transport = transport

    def _open_lock(self) -> int:
        if fcntl is None:
            raise _storage_error()
        fd: int | None = None
        try:
            self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            fd = os.open(
                self._lock_path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600
            )
            _verified_descriptor(fd)
            return fd
        except (OSError, ChatGPTPlanError):
            if fd is not None:
                os.close(fd)
            raise _storage_error() from None

    @contextmanager
    def _lock_now(self) -> Iterator[None]:
        fd = self._open_lock()
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise ChatGPTPlanError(
                    "chatgpt_busy", "Eine Anmeldung läuft. Bitte kurz warten.", 409
                ) from None
            yield
        finally:
            os.close(fd)

    @asynccontextmanager
    async def _lock(self) -> AsyncIterator[None]:
        fd = self._open_lock()
        try:
            started = monotonic()
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if monotonic() - started > 35:
                        raise ChatGPTPlanError(
                            "chatgpt_busy", "Eine Anmeldung läuft. Bitte später versuchen.", 409
                        ) from None
                    await asyncio.sleep(0.05)
            yield
        finally:
            os.close(fd)

    def _read(self) -> dict[str, Any]:
        try:
            fd = os.open(self.path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return {}
        except OSError:
            raise _storage_error() from None
        try:
            with os.fdopen(fd, "rb") as file:
                _verified_descriptor(file.fileno())
                raw = file.read(MAX_BYTES + 1)
            if len(raw) > MAX_BYTES:
                raise _storage_error()
            value = json.loads(raw)
            if not isinstance(value, dict):
                raise _storage_error()
            return value
        except (ValueError, OSError):
            raise _storage_error() from None

    def _write(self, record: dict[str, Any]) -> None:
        temporary = None
        try:
            fd, temporary = tempfile.mkstemp(prefix=".chatgpt-", dir=self.path.parent)
            with os.fdopen(fd, "w", encoding="utf-8") as file:
                os.fchmod(file.fileno(), 0o600)
                json.dump(record, file, ensure_ascii=True)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, self.path)
        except OSError:
            raise _storage_error() from None
        finally:
            if temporary is not None:
                Path(temporary).unlink(missing_ok=True)

    @staticmethod
    def _session_available(record: dict[str, Any]) -> bool:
        scope = record.get("scopes")
        expiry = record.get("expires_at")
        return (
            _client_id(record.get("client_id"))
            and _secret(record.get("subject"))
            and _secret(record.get("access_token"))
            and _secret(record.get("refresh_token"))
            and isinstance(expiry, (int, float))
            and math.isfinite(expiry)
            and isinstance(scope, list)
            and all(isinstance(s, str) for s in scope)
            and REQUIRED_SCOPES.issubset(scope)
        )

    def connected(self) -> bool:
        try:
            return self._session_available(self._read())
        except ChatGPTPlanError:
            return False

    def begin(self) -> str:
        with self._lock_now():
            record = self._read()
            host = record.get("ext_agent_host_id")
            if not isinstance(host, str) or not host.startswith("urn:uuid:"):
                host = "urn:uuid:" + str(uuid.uuid4())
                record["ext_agent_host_id"] = host
                self._write(record)
            client = record.get("client_id")
            subject = record.get("subject")
            if client is not None and (not _client_id(client) or not _secret(subject)):
                raise _storage_error()
            self._generation += 1
            pending = _Attempt(
                state=secrets.token_urlsafe(32),
                nonce=secrets.token_urlsafe(32),
                verifier=secrets.token_urlsafe(64),
                started=monotonic(),
                client_id=client if _client_id(client) else None,
                subject=subject,
                generation=self._generation,
            )
            challenge = base64.urlsafe_b64encode(
                hashlib.sha256(pending.verifier.encode("ascii")).digest()
            ).decode("ascii").rstrip("=")
            args = {
                "client_id": pending.client_id or FIRST_CLIENT,
                "ext_agent_host_id": host,
                "response_type": "code",
                "redirect_uri": self.redirect_uri,
                "scope": AUTH_SCOPES,
                "resource": RESOURCE,
                "state": pending.state,
                "nonce": pending.nonce,
                "code_challenge": challenge,
                "code_challenge_method": "S256",
            }
            if pending.client_id is None:
                args["agent_name_hint"] = "PoE2 Gear Trade Checker"
            elif _secret(record.get("id_token")):
                args["id_token_hint"] = record["id_token"]
            self._attempt = pending
            return AUTHORIZE + "?" + urlencode(args)

    def _consume(self, state: str) -> _Attempt:
        pending = self._attempt
        if (
            pending is None or monotonic() - pending.started > 600
            or not isinstance(state, str) or not STATE_RE.fullmatch(state)
            or not hmac.compare_digest(state, pending.state)
        ):
            raise _invalid_oauth("state")
        self._attempt = None
        return pending

    def cancel(self, state: str) -> None:
        self._consume(state)

    def _http(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=10.0, follow_redirects=False, trust_env=False, transport=self._transport,
            headers={"Accept": "application/json"},
        )

    @staticmethod
    def _object(response: httpx.Response) -> dict[str, Any]:
        if len(response.content) > MAX_BYTES:
            raise _provider_error()
        try:
            value = response.json()
        except ValueError:
            raise _provider_error() from None
        if not isinstance(value, dict):
            raise _provider_error()
        return value

    async def _exchange(
        self, http: httpx.AsyncClient, fields: dict[str, str], *, refresh: bool = False
    ) -> dict[str, Any]:
        try:
            response = await http.post(TOKEN, data={**fields, "resource": RESOURCE})
        except httpx.HTTPError:
            raise _provider_error("token-unreachable") from None
        if response.status_code == 429:
            raise ChatGPTPlanError(
                "chatgpt_auth_rate_limited", "ChatGPT begrenzt die Anfragen gerade. "
                "Bitte später erneut versuchen.", 429
            )
        if response.status_code >= 500 or response.is_redirect:
            raise _provider_error("token-unreachable")
        try:
            value = self._object(response)
        except ChatGPTPlanError:
            raise _provider_error("token-response") from None
        if response.status_code != 200:
            error = value.get("error")
            if refresh and error in ("invalid_grant", "invalid_client"):
                raise _reauthorize()
            if error == "invalid_grant":
                raise _invalid_oauth("token-code-rejected")
            if error == "invalid_client":
                raise _invalid_oauth("token-client-rejected")
            raise _invalid_oauth("token-rejected")
        return value

    async def _verify_id(
        self, http: httpx.AsyncClient, token: Any, client_id: str, nonce: str | None
    ) -> dict[str, Any]:
        if not _secret(token):
            raise _invalid_oauth("identity")
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError:
            raise _invalid_oauth("identity") from None
        if header.get("alg") != "RS256" or not _secret(header.get("kid"), 256):
            raise _invalid_oauth("identity")
        try:
            response = await http.get(JWKS)
            response.raise_for_status()
        except httpx.HTTPError:
            raise _provider_error("key-service") from None
        keys = self._object(response).get("keys")
        if not isinstance(keys, list):
            raise _provider_error("key-service")
        candidates = [
            key for key in keys if isinstance(key, dict) and key.get("kid") == header["kid"]
            and key.get("kty") == "RSA" and key.get("use", "sig") == "sig"
            and key.get("alg", "RS256") == "RS256"
        ]
        if len(candidates) != 1:
            raise _invalid_oauth("signing-key")
        try:
            key = jwt.PyJWK.from_dict(candidates[0], algorithm="RS256")
            claims = jwt.decode(
                token, key.key, algorithms=["RS256"], issuer=ISSUER, audience=client_id,
                options={"require": ["iss", "aud", "exp", "sub"]}, leeway=5,
            )
        except (jwt.ExpiredSignatureError, jwt.ImmatureSignatureError, jwt.InvalidIssuedAtError):
            raise _invalid_oauth("identity-time") from None
        except (ValueError, TypeError, OverflowError, jwt.PyJWTError):
            raise _invalid_oauth("identity") from None
        audience = claims["aud"]
        authorized = claims.get("azp")
        if (
            (authorized is not None and authorized != client_id)
            or (isinstance(audience, list) and len(audience) > 1 and authorized != client_id)
            or not _secret(claims["sub"])
        ):
            raise _invalid_oauth("identity")
        if nonce is not None:
            supplied = claims.get("nonce")
            if not isinstance(supplied, str) or not STATE_RE.fullmatch(supplied):
                raise _invalid_oauth("identity-nonce")
            if not hmac.compare_digest(supplied, nonce):
                raise _invalid_oauth("identity-nonce")
        return claims

    def _updated(
        self, record: dict[str, Any], tokens: dict[str, Any], *, refresh: bool
    ) -> dict[str, Any]:
        scope = tokens.get("scope")
        scopes = record.get("scopes", []) if refresh and scope is None else (
            scope.split() if isinstance(scope, str) else []
        )
        if not REQUIRED_SCOPES.issubset(scopes):
            raise _no_plan_scopes()
        access = tokens.get("access_token")
        renew = tokens.get("refresh_token", record.get("refresh_token") if refresh else None)
        lifetime = tokens.get("expires_in")
        token_type = tokens.get("token_type")
        if (
            not _secret(access) or not _secret(renew)
            or not isinstance(token_type, str) or token_type.lower() != "bearer"
            or isinstance(lifetime, bool) or not isinstance(lifetime, (int, float))
            or not 0 < lifetime <= 7 * 86400
        ):
            raise _invalid_oauth("token-fields")
        return {
            **record, "scopes": sorted(set(scopes)), "access_token": access,
            "refresh_token": renew, "expires_at": time() + lifetime, "token_type": "Bearer",
        }

    async def complete(self, state: str, code: str, client_id: str | None = None) -> None:
        pending = self._consume(state)
        if pending.client_id is not None and client_id not in {None, pending.client_id}:
            raise _invalid_oauth()
        client = pending.client_id or client_id
        if not _client_id(client) or not _secret(code, 4096):
            raise _invalid_oauth()
        async with self._lock(), self._http() as http:
            record = self._read()
            if (record.get("client_id") != pending.client_id
                    or pending.generation != self._generation):
                raise _invalid_oauth()
            tokens = await self._exchange(http, {
                "grant_type": "authorization_code", "client_id": client, "code": code,
                "code_verifier": pending.verifier, "redirect_uri": self.redirect_uri,
            })
            updated = self._updated(record, tokens, refresh=False)
            claims = await self._verify_id(http, tokens.get("id_token"), client, pending.nonce)
            if pending.subject is not None and not hmac.compare_digest(
                claims["sub"], pending.subject
            ):
                raise _invalid_oauth()
            if pending.generation != self._generation:
                raise _invalid_oauth()
            self._write({
                **updated, "client_id": client, "subject": claims["sub"],
                "issuer": ISSUER, "id_token": tokens["id_token"],
            })

    def _clear(self, record: dict[str, Any]) -> None:
        self._write({
            key: value for key, value in record.items()
            if key in {"client_id", "subject", "issuer", "ext_agent_host_id"}
        })

    async def access_token(self) -> str:
        async with self._lock():
            record = self._read()
            if not self._session_available(record):
                raise _reauthorize()
            if record["expires_at"] > time() + 60:
                return record["access_token"]
            async with self._http() as http:
                try:
                    tokens = await self._exchange(http, {
                        "grant_type": "refresh_token", "client_id": record["client_id"],
                        "refresh_token": record["refresh_token"],
                    }, refresh=True)
                    updated = self._updated(record, tokens, refresh=True)
                    if "id_token" in tokens:
                        claims = await self._verify_id(
                            http, tokens["id_token"], record["client_id"], None
                        )
                        if not hmac.compare_digest(claims["sub"], record["subject"]):
                            raise _invalid_oauth()
                        updated["id_token"] = tokens["id_token"]
                except ChatGPTPlanError as exc:
                    if exc.code in {
                        "chatgpt_login_required", "chatgpt_plan_not_granted", "chatgpt_invalid_oauth"
                    }:
                        self._clear(record)
                    raise
            self._write(updated)
            return updated["access_token"]

    async def disconnect(self) -> bool:
        self._generation += 1
        self._attempt = None
        async with self._lock():
            record = self._read()
            if not record:
                return True
            refresh = record.get("refresh_token")
            confirmed = refresh is None
            try:
                if _secret(refresh) and _client_id(record.get("client_id")):
                    async with self._http() as http:
                        for attempt in range(3):
                            try:
                                discovery = await http.get(DISCOVERY)
                                discovery.raise_for_status()
                                metadata = self._object(discovery)
                                if (
                                    metadata.get("issuer") != ISSUER
                                    or metadata.get("revocation_endpoint") != REVOKE
                                ):
                                    break
                                response = await http.post(REVOKE, data={
                                    "token": refresh, "token_type_hint": "refresh_token",
                                    "client_id": record["client_id"],
                                })
                                if response.status_code == 200:
                                    confirmed = True
                                    break
                                if response.status_code < 500:
                                    break
                            except (ChatGPTPlanError, httpx.HTTPError):
                                pass
                            if attempt < 2:
                                await asyncio.sleep(0.25 * 2 ** attempt)
            finally:
                self._clear(record)
            return confirmed
