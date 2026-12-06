import asyncio
import base64
import hashlib
import json
import stat
from time import time
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app.core.chatgpt_plan import (
    AUTHORIZE,
    DISCOVERY,
    FIRST_CLIENT,
    ISSUER,
    JWKS,
    RESOURCE,
    REVOKE,
    TOKEN,
    ChatGPTPlanError,
    ChatGPTPlanSession,
)

CALLBACK = "http://127.0.0.1:8080/api/auth/chatgpt/callback"
CLIENT = "oaiapp_mock"
SCOPES = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"


@pytest.fixture
def anyio_backend():
    return "asyncio"


def query(url):
    assert url.startswith(AUTHORIZE + "?")
    return {key: items[0] for key, items in parse_qs(urlsplit(url).query).items()}


class OAuthMock:
    def __init__(self):
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.nonce = ""
        self.challenge = ""
        self.override = {}
        self.token_override = {}
        self.bad_signature = False
        self.refresh = 0
        self.revoke = 0
        self.revocation_status = 200
        self.token_requests = 0

    async def handle(self, request):
        url = str(request.url)
        fields = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        if url == DISCOVERY:
            return httpx.Response(200, json={"issuer": ISSUER, "revocation_endpoint": REVOKE})
        if url == JWKS:
            public = jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key(), as_dict=True)
            return httpx.Response(200, json={"keys": [{**public, "kid": "mock-1", "alg": "RS256"}]})
        assert fields["client_id"] == CLIENT
        if url == REVOKE:
            assert fields["token_type_hint"] == "refresh_token"
            assert fields["token"].startswith("refresh-")
            self.revoke += 1
            return httpx.Response(self.revocation_status)
        assert url == TOKEN
        assert fields["resource"] == RESOURCE
        self.token_requests += 1
        if fields["grant_type"] == "refresh_token":
            self.refresh += 1
            assert fields["refresh_token"] == "refresh-original"
            assert "scope" not in fields
            await asyncio.sleep(.075)
            return httpx.Response(200, json={
                "token_type": "bearer", "access_token": "access-renewed",
                "refresh_token": "refresh-rotated", "expires_in": 3600,
            })
        assert fields["grant_type"] == "authorization_code"
        assert fields["redirect_uri"] == CALLBACK
        assert fields["code"] == "test-code"
        assert "client_secret" not in fields
        assert base64.urlsafe_b64encode(
            hashlib.sha256(fields["code_verifier"].encode()).digest()
        ).decode().rstrip("=") == self.challenge
        claims = {
            "iss": ISSUER, "aud": CLIENT, "exp": int(time()) + 240,
            "sub": "account-1", "nonce": self.nonce, **self.override,
        }
        key = self.key if not self.bad_signature else rsa.generate_private_key(
            public_exponent=65537, key_size=2048
        )
        return httpx.Response(200, json={
            "id_token": jwt.encode(claims, key, algorithm="RS256", headers={"kid": "mock-1"}),
            "scope": SCOPES, "token_type": "Bearer", "expires_in": 3600,
            "access_token": "access-original", "refresh_token": "refresh-original",
            **self.token_override,
        })

    def begin(self, flow):
        params = query(flow.begin())
        assert params["code_challenge_method"] == "S256"
        assert params["redirect_uri"] == CALLBACK
        assert params["resource"] == RESOURCE
        self.nonce = params["nonce"]
        self.challenge = params["code_challenge"]
        return params


@pytest.fixture
def flow(tmp_path):
    mock = OAuthMock()
    path = tmp_path / "private" / "session.json"
    app = ChatGPTPlanSession(path, CALLBACK, transport=httpx.MockTransport(mock.handle))
    return mock, path, app


@pytest.mark.anyio
async def test_pkce_state_and_signed_token_persistence(flow):
    mock, path, app = flow
    auth = mock.begin(app)
    assert auth["client_id"] == FIRST_CLIENT
    assert auth["agent_name_hint"] == "PoE2 Gear Trade Checker"
    assert auth["ext_agent_host_id"].startswith("urn:uuid:")
    assert not app.connected()
    with pytest.raises(ChatGPTPlanError, match="nicht bestätigt"):
        await app.complete("wrong-state", "test-code", CLIENT)
    assert mock.token_requests == 0
    await app.complete(auth["state"], "test-code", CLIENT)
    assert app.connected()
    assert await app.access_token() == "access-original"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.with_name("session.json.lock").stat().st_mode) == 0o600
    persisted = json.loads(path.read_text())
    assert persisted["client_id"] == CLIENT
    assert persisted["subject"] == "account-1"
    with pytest.raises(ChatGPTPlanError):
        await app.complete(auth["state"], "test-code", CLIENT)
    returning = mock.begin(app)
    assert returning["client_id"] == CLIENT
    assert returning["state"] != auth["state"]
    assert returning["nonce"] != auth["nonce"]
    assert returning["ext_agent_host_id"] == auth["ext_agent_host_id"]
    assert "agent_name_hint" not in returning
    assert returning["id_token_hint"] == persisted["id_token"]


@pytest.mark.anyio
@pytest.mark.parametrize("changes", [
    {"iss": "https://incorrect.example"},
    {"aud": "oaiapp_other"},
    {"exp": 1},
    {"nonce": "incorrect"},
    {"aud": [CLIENT, "additional-client"]},
])
async def test_rejects_bad_identity_claims_without_storing_tokens(flow, changes):
    mock, path, app = flow
    auth = mock.begin(app)
    mock.override.update(changes)
    with pytest.raises(ChatGPTPlanError):
        await app.complete(auth["state"], "test-code", CLIENT)
    assert not app.connected()
    assert "access_token" not in path.read_text()


@pytest.mark.anyio
async def test_rejects_bad_signature_missing_scope_and_client_without_tokens(flow):
    mock, path, app = flow
    auth = mock.begin(app)
    with pytest.raises(ChatGPTPlanError):
        await app.complete(auth["state"], "test-code", FIRST_CLIENT)
    auth = mock.begin(app)
    mock.bad_signature = True
    with pytest.raises(ChatGPTPlanError):
        await app.complete(auth["state"], "test-code", CLIENT)
    mock.bad_signature = False
    auth = mock.begin(app)
    mock.token_override["scope"] = "openid profile offline_access resource.invoke"
    with pytest.raises(ChatGPTPlanError) as error:
        await app.complete(auth["state"], "test-code", CLIENT)
    assert error.value.code == "chatgpt_plan_not_granted"
    assert not app.connected()
    assert "access_token" not in path.read_text()


@pytest.mark.anyio
async def test_two_instances_refresh_once_and_preserve_latest_rotation(flow):
    mock, path, first = flow
    mock.token_override["expires_in"] = 30
    auth = mock.begin(first)
    await first.complete(auth["state"], "test-code", CLIENT)
    other = ChatGPTPlanSession(path, CALLBACK, transport=httpx.MockTransport(mock.handle))
    assert await asyncio.gather(first.access_token(), other.access_token()) == [
        "access-renewed", "access-renewed"
    ]
    assert mock.refresh == 1
    assert json.loads(path.read_text())["refresh_token"] == "refresh-rotated"


@pytest.mark.anyio
async def test_does_not_replace_registered_account_and_signout_revokes(flow):
    mock, path, app = flow
    auth = mock.begin(app)
    await app.complete(auth["state"], "test-code", CLIENT)
    auth = mock.begin(app)
    mock.override["sub"] = "different-account"
    with pytest.raises(ChatGPTPlanError):
        await app.complete(auth["state"], "test-code")
    assert app.connected()
    assert await app.disconnect() is True
    assert mock.revoke == 1
    assert not app.connected()
    assert not {"access_token", "refresh_token", "id_token"}.intersection(json.loads(path.read_text()))
    auth = mock.begin(app)
    assert auth["client_id"] == CLIENT
    assert "id_token_hint" not in auth
    app.cancel(auth["state"])
    with pytest.raises(ChatGPTPlanError):
        await app.complete(auth["state"], "test-code")


@pytest.mark.anyio
async def test_disconnect_clears_local_tokens_even_if_remote_revocation_fails(flow):
    mock, path, app = flow
    auth = mock.begin(app)
    await app.complete(auth["state"], "test-code", CLIENT)
    mock.revocation_status = 503
    assert await app.disconnect() is False
    assert mock.revoke == 3
    assert not app.connected()
    assert json.loads(path.read_text())["client_id"] == CLIENT


@pytest.mark.parametrize("redirect", [
    "https://127.0.0.1:8080/callback", "http://localhost:8080/callback",
    "http://127.0.0.1:8080/callback?token=1", "http://10.0.0.1:8080/callback",
])
def test_rejects_noncanonical_callback_urls(tmp_path, redirect):
    with pytest.raises(ChatGPTPlanError):
        ChatGPTPlanSession(tmp_path / "session.json", redirect)


def test_refuses_permissive_or_symlink_credential_file(flow, tmp_path):
    mock, path, app = flow
    mock.begin(app)
    path.chmod(0o644)
    with pytest.raises(ChatGPTPlanError, match="geschützte"):
        mock.begin(app)
    path.unlink()
    target = tmp_path / "unrelated.json"
    target.write_text("{}")
    path.symlink_to(target)
    with pytest.raises(ChatGPTPlanError, match="geschützte"):
        mock.begin(app)
    assert target.read_text() == "{}"
