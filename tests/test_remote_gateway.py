"""Synthetic tests for the authentication gateway. No catalog, GRID data or real network is used."""

import base64
import hashlib
import io
import json
import logging
import os
from collections.abc import Iterator
from pathlib import Path

import cbor2
import httpx
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from nexus_gateway.app import COOKIE, create_app, safe_next
from nexus_gateway.cli import main as cli_main
from nexus_gateway.config import ConfigError, GatewayConfig, load_config
from nexus_gateway.store import PIN_CREDENTIAL_ID, AuthStore
from starlette.testclient import TestClient

ORIGIN = "https://nexus.example.test"
RP_ID = "nexus.example.test"


def b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unb64u(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


class SoftAuthenticator:
    """Platform-authenticator stand-in that produces standard WebAuthn structures."""

    def __init__(self, rp_id: str = RP_ID, origin: str = ORIGIN) -> None:
        self.rp_id = rp_id
        self.origin = origin
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.credential_id = os.urandom(16)
        self.sign_count = 0
        self.user_handle: str | None = None

    def _cose(self) -> bytes:
        numbers = self.key.public_key().public_numbers()
        return cbor2.dumps(
            {1: 2, 3: -7, -1: 1, -2: numbers.x.to_bytes(32, "big"), -3: numbers.y.to_bytes(32, "big")}
        )

    def _client(self, kind: str, challenge: str, origin: str | None) -> bytes:
        return json.dumps(
            {"type": kind, "challenge": challenge, "origin": origin or self.origin, "crossOrigin": False}
        ).encode()

    def create(self, options: dict, *, origin: str | None = None, uv: bool = True) -> dict:
        self.user_handle = options["user"]["id"]
        flags = 0x01 | (0x04 if uv else 0) | 0x40
        auth_data = (
            hashlib.sha256(self.rp_id.encode()).digest()
            + bytes([flags])
            + self.sign_count.to_bytes(4, "big")
            + bytes(16)
            + len(self.credential_id).to_bytes(2, "big")
            + self.credential_id
            + self._cose()
        )
        attestation = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": auth_data})
        return {
            "id": b64u(self.credential_id),
            "rawId": b64u(self.credential_id),
            "type": "public-key",
            "clientExtensionResults": {},
            "response": {
                "clientDataJSON": b64u(self._client("webauthn.create", options["challenge"], origin)),
                "attestationObject": b64u(attestation),
                "transports": ["internal"],
            },
        }

    def get(
        self, options: dict, *, origin: str | None = None, uv: bool = True, count: int | None = None
    ) -> dict:
        self.sign_count = self.sign_count + 1 if count is None else count
        flags = 0x01 | (0x04 if uv else 0)
        auth_data = (
            hashlib.sha256(self.rp_id.encode()).digest() + bytes([flags]) + self.sign_count.to_bytes(4, "big")
        )
        client = self._client("webauthn.get", options["challenge"], origin)
        signature = self.key.sign(auth_data + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        return {
            "id": b64u(self.credential_id),
            "rawId": b64u(self.credential_id),
            "type": "public-key",
            "clientExtensionResults": {},
            "response": {
                "clientDataJSON": b64u(client),
                "authenticatorData": b64u(auth_data),
                "signature": b64u(signature),
                "userHandle": self.user_handle,
            },
        }


class Upstreams:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.port == 8871:
            return httpx.Response(
                200, json={"origin": "synthetic", "path": request.url.path}, headers={"set-cookie": "x=1"}
            )
        if request.url.path == "/redirect":
            return httpx.Response(307, headers={"location": "http://127.0.0.1:3371/explorer?x=1"})
        if request.url.path == "/manifest.webmanifest":
            return httpx.Response(200, json={"name": "Nexus"})
        return httpx.Response(200, text="<html>Synthetic page</html>", headers={"x-powered-by": "Next.js"})


class Clock:
    def __init__(self) -> None:
        self.now = 1_900_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def env(tmp_path: Path) -> Iterator[tuple[TestClient, AuthStore, GatewayConfig, Upstreams, Clock]]:
    config = GatewayConfig(
        home=tmp_path, origin=ORIGIN, session_idle_seconds=3600, session_absolute_seconds=7200
    )
    clock = Clock()
    store = AuthStore(config.database, clock)
    upstreams = Upstreams()
    app = create_app(
        config, store, clock=clock, transport=httpx.MockTransport(upstreams), attempts_per_minute=1000
    )
    with TestClient(app, base_url=ORIGIN) as client:
        yield client, store, config, upstreams, clock


H = {"origin": ORIGIN}


def register(
    client: TestClient, store: AuthStore, device: SoftAuthenticator, **kwargs: object
) -> httpx.Response:
    token = store.create_invite("Phone", 600)
    options = client.post("/auth/register/options", json={"invite": token}, headers=H)
    assert options.status_code == 200
    body = options.json()
    credential = device.create(body["options"], **kwargs)  # type: ignore[arg-type]
    return client.post(
        "/auth/register/verify", json={"ceremony": body["ceremony"], "credential": credential}, headers=H
    )


def login(client: TestClient, device: SoftAuthenticator, **kwargs: object) -> httpx.Response:
    body = client.post("/auth/login/options", json={}, headers=H).json()
    assertion = device.get(body["options"], **kwargs)  # type: ignore[arg-type]
    return client.post(
        "/auth/login/verify",
        json={"ceremony": body["ceremony"], "credential": assertion, "next": "/explorer"},
        headers=H,
    )


def test_private_paths_require_a_session(env) -> None:
    client, _, _, upstreams, _ = env
    page = client.get("/draft/preparation", headers={"accept": "text/html"}, follow_redirects=False)
    assert page.status_code == 303
    assert page.headers["location"] == "/auth/login?next=%2Fdraft%2Fpreparation"
    api = client.get("/api/enrichment/matches")
    assert api.status_code == 401
    assert "origin" not in api.text
    assert client.post("/api/enrichment/draft/v1/options", json={}, headers=H).status_code == 401
    assert upstreams.requests == []
    assert api.headers["cache-control"] == "no-store"
    assert api.headers["x-frame-options"] == "DENY"


def test_host_validation_and_health(env, tmp_path: Path) -> None:
    client, *_ = env
    assert client.get("/draft/preparation", headers={"host": "evil.example"}).status_code == 421
    assert client.get("/_gateway/health").text == "ok"
    config = GatewayConfig(home=tmp_path, origin=ORIGIN)
    local = TestClient(
        create_app(config, transport=httpx.MockTransport(Upstreams())), base_url="http://127.0.0.1:3381"
    )
    assert local.get("/_gateway/health").status_code == 200
    assert local.get("/auth/login").status_code == 421


def test_registration_login_and_authorized_proxy(env) -> None:
    client, store, _, upstreams, _ = env
    device = SoftAuthenticator()
    registered = register(client, store, device)
    assert registered.status_code == 200, registered.text
    assert registered.json()["label"] == "Phone"
    signed_in = login(client, device)
    assert signed_in.status_code == 200, signed_in.text
    assert signed_in.json()["next"] == "/explorer"
    cookie = signed_in.headers["set-cookie"]
    assert cookie.startswith(f"{COOKIE}=")
    for attribute in ("HttpOnly", "Secure", "Path=/", "SameSite=lax"):
        assert attribute.lower() in cookie.lower()

    api = client.get(
        "/api/enrichment/matches?page=2",
        headers={"x-forwarded-for": "203.0.113.9", "authorization": "Bearer x", "tailscale-user-login": "a"},
    )
    assert api.status_code == 200
    assert api.json()["path"] == "/enrichment/matches"
    forwarded = upstreams.requests[-1]
    assert forwarded.url.host == "127.0.0.1" and forwarded.url.port == 8871
    assert forwarded.url.query == b"page=2"
    for header in ("cookie", "authorization", "x-forwarded-for", "tailscale-user-login", "origin"):
        assert header not in forwarded.headers
    assert "set-cookie" not in api.headers
    assert api.headers["cache-control"] == "no-store"

    draft = client.post("/api/enrichment/draft/v1/preparation", json={"rival_id": "t"}, headers=H)
    assert draft.status_code == 200
    assert upstreams.requests[-1].content == b'{"rival_id":"t"}'
    rank = client.post("/api/enrichment/draft/v1/fearless-risk", json={}, headers=H)
    assert rank.status_code == 200
    assert upstreams.requests[-1].url.path == "/enrichment/draft/v1/fearless-risk"
    client.post("/api/enrichment/draft/v1/ban-clean", json={}, headers=H)
    assert upstreams.requests[-1].url.path == "/enrichment/draft/v1/ban-clean"
    standard = client.post("/api/enrichment/draft/v1/standard-risk", json={}, headers=H)
    assert standard.status_code == 200
    assert upstreams.requests[-1].url.path == "/enrichment/draft/v1/standard-risk"

    page = client.get("/draft/preparation")
    assert page.status_code == 200
    assert "x-powered-by" not in page.headers
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]


def test_invites_are_required_single_use_expiring_and_replaced(env) -> None:
    client, store, _, _, clock = env
    assert client.post("/auth/register/options", json={"invite": "x" * 43}, headers=H).status_code == 400
    assert client.post("/auth/register/options", json={}, headers=H).status_code == 400

    expired = store.create_invite("Phone", 600)
    clock.now += 601
    assert client.post("/auth/register/options", json={"invite": expired}, headers=H).status_code == 400

    first = store.create_invite("Phone", 600)
    second = store.create_invite("Tablet", 600)
    assert client.post("/auth/register/options", json={"invite": first}, headers=H).status_code == 400
    options = client.post("/auth/register/options", json={"invite": second}, headers=H).json()
    device = SoftAuthenticator()
    verified = client.post(
        "/auth/register/verify",
        json={"ceremony": options["ceremony"], "credential": device.create(options["options"])},
        headers=H,
    )
    assert verified.json()["label"] == "Tablet"
    assert client.post("/auth/register/options", json={"invite": second}, headers=H).status_code == 400


def test_invite_consumed_by_parallel_ceremony_cannot_register_twice(env) -> None:
    client, store, *_ = env
    token = store.create_invite("Phone", 600)
    a = client.post("/auth/register/options", json={"invite": token}, headers=H).json()
    b = client.post("/auth/register/options", json={"invite": token}, headers=H).json()
    one, two = SoftAuthenticator(), SoftAuthenticator()
    ok = client.post(
        "/auth/register/verify",
        json={"ceremony": a["ceremony"], "credential": one.create(a["options"])},
        headers=H,
    )
    assert ok.status_code == 200
    late = client.post(
        "/auth/register/verify",
        json={"ceremony": b["ceremony"], "credential": two.create(b["options"])},
        headers=H,
    )
    assert late.status_code == 400
    assert len(store.credentials()) == 1


def test_duplicate_registration_is_rejected(env) -> None:
    client, store, *_ = env
    device = SoftAuthenticator()
    assert register(client, store, device).status_code == 200
    assert register(client, store, device).status_code == 400
    assert len(store.credentials()) == 1


@pytest.mark.parametrize(
    ("kwargs", "headers"),
    [
        ({"origin": "https://attacker.example"}, H),
        ({"uv": False}, H),
        ({}, {"origin": "https://attacker.example"}),
        ({}, {}),
    ],
)
def test_registration_rejects_bad_origin_and_missing_user_verification(env, kwargs, headers) -> None:
    client, store, *_ = env
    token = store.create_invite("Phone", 600)
    options = client.post("/auth/register/options", json={"invite": token}, headers=H).json()
    credential = SoftAuthenticator().create(options["options"], **kwargs)
    result = client.post(
        "/auth/register/verify",
        json={"ceremony": options["ceremony"], "credential": credential},
        headers=headers,
    )
    assert result.status_code in (400, 403)
    assert store.credentials() == []


def test_login_failures(env) -> None:
    client, store, *_ = env
    device = SoftAuthenticator()
    register(client, store, device)
    assert login(client, SoftAuthenticator()).status_code == 400
    assert login(client, device, origin="https://attacker.example").status_code == 400
    assert login(client, device, uv=False).status_code == 400
    assert login(client, device, count=10).status_code == 200
    assert login(client, device, count=10).status_code == 400
    assert (
        client.post("/auth/login/verify", json={"ceremony": "x", "credential": {}}, headers=H).status_code
        == 400
    )
    assert (
        client.post(
            "/auth/login/verify", data="nope", headers={**H, "content-type": "text/plain"}
        ).status_code
        == 415
    )
    other = SoftAuthenticator()
    other.credential_id = device.credential_id
    other.user_handle = device.user_handle
    assert login(client, other).status_code == 400


def test_pin_login_creates_secure_session_and_proxies_only_after_authentication(env) -> None:
    client, store, _, upstreams, _ = env
    assert client.post("/auth/pin", json={"pin": "48291"}, headers=H).status_code == 401
    assert client.get("/api/enrichment/filters").status_code == 401
    route = "/api/enrichment/draft/v1/ban-clean"
    body = {"phase": 1, "rows": [[0] * 26], "costs": [0]}
    assert client.post(route, json=body, headers=H).status_code == 401
    store.set_pin("48291", RP_ID)
    response = client.post("/auth/pin", json={"pin": "48291", "next": "/explorer"}, headers=H)
    assert response.status_code == 200
    set_cookie = response.headers["set-cookie"]
    for attribute in ("HttpOnly", "Secure", "Path=/", "SameSite=lax"):
        assert attribute.lower() in set_cookie.lower()
    assert response.json()["next"] == "/explorer"
    assert store.credentials() == []
    assert store.active_credential(PIN_CREDENTIAL_ID, RP_ID) is None
    assert client.get("/api/enrichment/filters").status_code == 200
    assert upstreams.requests[-1].url.port == 8871
    assert client.post(route, json=body).status_code == 403
    response = client.post(route, json=body, headers=H)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert upstreams.requests[-1].url.path == "/enrichment/draft/v1/ban-clean"
    assert "cookie" not in upstreams.requests[-1].headers


def test_login_page_offers_only_pin_control(env) -> None:
    client, *_ = env
    response = client.get("/auth/login")
    assert response.status_code == 200
    assert 'id="pin-form"' in response.text
    assert 'id="action"' not in response.text
    assert "passkey" not in response.text.lower().replace("passkey.js", "")
    assert 'autocomplete="off"' in response.text


def test_pin_lockout_persists_until_local_reset(env) -> None:
    client, store, *_ = env
    store.set_pin("48291", RP_ID)
    results = [client.post("/auth/pin", json={"pin": "00000"}, headers=H).status_code for _ in range(10)]
    assert results == [401] * 9 + [423]
    assert store.pin_state() == "locked"
    assert client.post("/auth/pin", json={"pin": "48291"}, headers=H).status_code == 423
    store.set_pin("73519", RP_ID)
    assert store.pin_state() == "enabled"
    assert client.post("/auth/pin", json={"pin": "73519"}, headers=H).status_code == 200


def test_pin_sessions_are_revoked_when_pin_is_replaced_or_disabled(env) -> None:
    client, store, *_ = env
    store.set_pin("48291", RP_ID)
    assert client.post("/auth/pin", json={"pin": "48291"}, headers=H).status_code == 200
    old_session = client.cookies.get(COOKIE)
    store.set_pin("73519", RP_ID)
    assert not store.validate_session(old_session, 3600, RP_ID)
    assert client.get("/api/enrichment/filters").status_code == 401
    assert client.post("/auth/pin", json={"pin": "48291"}, headers=H).status_code == 401
    assert client.post("/auth/pin", json={"pin": "73519"}, headers=H).status_code == 200
    active_session = client.cookies.get(COOKIE)
    assert store.disable_pin()
    assert store.pin_state() == "disabled"
    assert not store.validate_session(active_session, 3600, RP_ID)
    assert client.get("/api/enrichment/filters").status_code == 401
    assert client.post("/auth/pin", json={"pin": "73519"}, headers=H).status_code == 401


def test_pin_login_requires_same_origin_and_valid_numeric_input(env) -> None:
    client, store, *_ = env
    store.set_pin("48291", RP_ID)
    assert client.post(
        "/auth/pin", json={"pin": "48291"}, headers={"origin": "https://attacker.example"}
    ).status_code == 403
    for pin in ("12a4", "１２３４", "123", "1" * 13):
        assert client.post("/auth/pin", json={"pin": pin}, headers=H).status_code == 400
    assert client.post("/auth/pin", json={"pin": "48291"}, headers=H).status_code == 200


def test_user_handle_mismatch_is_rejected(env) -> None:
    client, store, *_ = env
    device = SoftAuthenticator()
    register(client, store, device)
    device.user_handle = b64u(b"someone-else")
    assert login(client, device).status_code == 400


def test_challenge_cannot_be_replayed(env) -> None:
    client, store, *_ = env
    device = SoftAuthenticator()
    register(client, store, device)
    body = client.post("/auth/login/options", json={}, headers=H).json()
    assertion = device.get(body["options"])
    payload = {"ceremony": body["ceremony"], "credential": assertion}
    assert client.post("/auth/login/verify", json=payload, headers=H).status_code == 200
    client.cookies.clear()
    assert client.post("/auth/login/verify", json=payload, headers=H).status_code == 400


def test_ceremony_expires(env) -> None:
    client, store, _, _, clock = env
    device = SoftAuthenticator()
    register(client, store, device)
    body = client.post("/auth/login/options", json={}, headers=H).json()
    clock.now += 301
    payload = {"ceremony": body["ceremony"], "credential": device.get(body["options"])}
    assert client.post("/auth/login/verify", json=payload, headers=H).status_code == 400


def test_sessions_expire_rotate_and_revoke(env) -> None:
    client, store, _, _, clock = env
    device = SoftAuthenticator()
    register(client, store, device)
    login(client, device)
    first = client.cookies.get(COOKIE)
    assert client.get("/api/enrichment/filters").status_code == 200
    login(client, device)
    assert client.cookies.get(COOKIE) != first
    assert not store.validate_session(first, 3600, RP_ID)

    clock.now += 3599
    assert client.get("/api/enrichment/filters").status_code == 200
    clock.now += 3000
    assert client.get("/api/enrichment/filters").status_code == 200
    clock.now += 700
    assert client.get("/api/enrichment/filters").status_code == 401  # absolute lifetime

    login(client, device)
    clock.now += 3600
    assert client.get("/api/enrichment/filters").status_code == 401  # idle timeout

    login(client, device)
    assert store.revoke_sessions() == 1
    assert client.get("/api/enrichment/filters").status_code == 401


def test_logout_requires_same_origin_and_invalidates_session(env) -> None:
    client, store, *_ = env
    device = SoftAuthenticator()
    register(client, store, device)
    login(client, device)
    token = client.cookies.get(COOKIE)
    assert client.post("/auth/logout", headers={"origin": "https://attacker.example"}).status_code == 403
    out = client.post("/auth/logout", headers=H, follow_redirects=False)
    assert out.status_code == 303
    assert out.headers["location"] == "/auth/login?signed_out=1"
    assert not store.validate_session(token, 3600, RP_ID)
    client.cookies.set(COOKIE, token, domain=RP_ID)
    assert client.get("/api/enrichment/filters").status_code == 401


def test_revoked_credential_closes_sessions_and_blocks_login(env) -> None:
    client, store, *_ = env
    device = SoftAuthenticator()
    register(client, store, device)
    login(client, device)
    assert client.get("/api/enrichment/filters").status_code == 200
    assert store.revoke_credential(device.credential_id.hex()[:12]) == 1
    assert client.get("/api/enrichment/filters").status_code == 401
    assert login(client, device).status_code == 400
    assert store.credentials()[0].revoked_at is not None


def test_recovery_invite_adds_a_device_after_revocation(env) -> None:
    client, store, *_ = env
    lost = SoftAuthenticator()
    register(client, store, lost)
    store.revoke_credential(lost.credential_id.hex()[:8])
    replacement = SoftAuthenticator()
    assert register(client, store, replacement).status_code == 200
    assert login(client, replacement).status_code == 200


def test_api_allowlist_methods_and_paths(env) -> None:
    client, store, _, upstreams, _ = env
    device = SoftAuthenticator()
    register(client, store, device)
    login(client, device)
    before = len(upstreams.requests)
    for path in ("/api/docs", "/api/openapi.json", "/api/health", "/api/catalog/status", "/api/matches"):
        assert client.get(path).status_code == 404
    assert client.post("/api/enrichment/matches", json={}, headers=H).status_code == 404
    assert client.get("/api/enrichment/draft/v1/options").status_code == 404
    assert client.post("/api/enrichment/draft/v1/options", json={}).status_code == 403
    assert client.delete("/explorer").status_code == 405
    assert client.get("/api/enrichment/%2e%2e/catalog/status").status_code == 400
    assert client.get("/api/enrichment/series/a%2fb").status_code == 400
    big = client.post("/api/enrichment/draft/v1/options", content=b"x" * (65 * 1024), headers=H)
    assert big.status_code == 413
    assert len(upstreams.requests) == before


def test_public_assets_and_redirect_rewrite(env) -> None:
    client, store, _, upstreams, _ = env
    assert client.get("/manifest.webmanifest").json() == {"name": "Nexus"}
    assert client.get("/auth/assets/passkey.js").status_code == 200
    assert client.get("/auth/assets/other.js").status_code == 404
    login_page = client.get("/auth/login")
    assert "script-src 'self';" in login_page.headers["content-security-policy"]
    assert "unsafe-inline" not in login_page.headers["content-security-policy"]
    device = SoftAuthenticator()
    register(client, store, device)
    login(client, device)
    redirected = client.get("/redirect", follow_redirects=False)
    assert redirected.headers["location"] == "/explorer?x=1"
    assert client.get("/auth/login", follow_redirects=False).headers["location"] == "/draft/preparation"


def test_authentication_attempts_are_rate_limited(tmp_path: Path) -> None:
    clock = Clock()
    config = GatewayConfig(home=tmp_path, origin=ORIGIN)
    app = create_app(
        config, AuthStore(config.database, clock), clock=clock, transport=httpx.MockTransport(Upstreams())
    )
    client = TestClient(app, base_url=ORIGIN)
    codes = [client.post("/auth/login/options", json={}, headers=H).status_code for _ in range(11)]
    assert codes[:10] == [200] * 10
    assert codes[10] == 429
    assert client.post("/auth/register/options", json={"invite": "x" * 43}, headers=H).status_code == 429
    clock.now += 61
    assert client.post("/auth/login/options", json={}, headers=H).status_code == 200
    assert client.post("/auth/pin", json={"pin": "48291"}, headers=H).status_code == 401
    clock.now += 61
    codes = [client.post("/auth/pin", json={"pin": "48291"}, headers=H).status_code for _ in range(11)]
    assert codes[:10] == [401] * 10
    assert codes[10] == 429


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("/explorer?page=2", "/explorer?page=2"),
        ("//evil.example", "/draft/preparation"),
        ("/\\evil.example", "/draft/preparation"),
        ("https://evil.example", "/draft/preparation"),
        ("/auth/login", "/draft/preparation"),
        ("/api/enrichment/matches", "/draft/preparation"),
        (None, "/draft/preparation"),
    ],
)
def test_safe_next(value, expected) -> None:
    assert safe_next(value) == expected


def test_config_validation_and_loading(tmp_path: Path) -> None:
    for origin in ("http://nexus.example.test", "https://127.0.0.1", "https://nexus.example.test/path"):
        with pytest.raises(ConfigError):
            GatewayConfig(home=tmp_path, origin=origin)
    with pytest.raises(ConfigError):
        GatewayConfig(home=tmp_path, origin=ORIGIN, api_upstream="http://192.0.2.1:8871")
    with pytest.raises(ConfigError):
        load_config(tmp_path)
    (tmp_path / "remote.json").write_text(json.dumps({"origin": ORIGIN, "gateway": {"port": 3390}}))
    assert load_config(tmp_path).port == 3390
    (tmp_path / "remote.json").write_text(json.dumps({"origin": ORIGIN, "gateway": {"debug": True}}))
    with pytest.raises(ConfigError):
        load_config(tmp_path)


def test_cli_never_prints_invites_outside_a_console(tmp_path: Path, monkeypatch, capsys) -> None:
    (tmp_path / "remote.json").write_text(json.dumps({"origin": ORIGIN}))
    monkeypatch.setenv("NEXUS_REMOTE_HOME", str(tmp_path))
    assert cli_main(["invite", "--no-qr"]) == 2
    captured = capsys.readouterr()
    assert "/auth/enroll#" not in captured.out + captured.err
    assert cli_main(["status"]) == 0
    assert "active_passkeys=0" in capsys.readouterr().out
    assert cli_main(["revoke-credential", "zz"]) == 1


def test_cli_pin_stdin_rejects_bad_values_and_stores_only_hash(tmp_path: Path, monkeypatch, capsys) -> None:
    (tmp_path / "remote.json").write_text(json.dumps({"origin": ORIGIN}))
    monkeypatch.setenv("NEXUS_REMOTE_HOME", str(tmp_path))
    monkeypatch.setattr("nexus_gateway.cli.sys.stdin", io.StringIO("12x4\n"))
    assert cli_main(["set-pin", "--stdin"]) == 1
    assert "12x4" not in capsys.readouterr().out
    assert cli_main(["status"]) == 0
    assert "pin_login=disabled" in capsys.readouterr().out
    pin = "73519"
    monkeypatch.setattr("nexus_gateway.cli.sys.stdin", io.StringIO(pin + "\n"))
    assert cli_main(["set-pin", "--stdin"]) == 0
    captured = capsys.readouterr()
    assert pin not in captured.out + captured.err
    database = b"".join(path.read_bytes() for path in tmp_path.glob("auth.sqlite3*"))
    assert pin.encode() not in database
    assert cli_main(["status"]) == 0
    assert "pin_login=enabled" in capsys.readouterr().out


def test_gateway_logs_omit_request_urls(env, caplog, tmp_path: Path, monkeypatch) -> None:
    (tmp_path / "remote.json").write_text(json.dumps({"origin": ORIGIN}))
    monkeypatch.setenv("NEXUS_REMOTE_HOME", str(tmp_path))
    from nexus_gateway.app import create_from_environment

    create_from_environment()
    client, store, *_ = env
    device = SoftAuthenticator()
    register(client, store, device)
    login(client, device)
    caplog.clear()
    with caplog.at_level(logging.INFO):
        client.get("/api/enrichment/series/private-series-id?team=private-team")
        client.post("/auth/login/verify", json={"ceremony": "x", "credential": {}}, headers=H)
    assert "private-series-id" not in caplog.text
    assert "private-team" not in caplog.text
    assert "auth_failed" in caplog.text


def test_store_keeps_only_token_digests(tmp_path: Path) -> None:
    store = AuthStore(tmp_path / "auth.sqlite3")
    token = store.create_invite("Phone", 600)
    raw = (tmp_path / "auth.sqlite3").read_bytes() + b"".join(
        p.read_bytes() for p in tmp_path.glob("auth.sqlite3-*")
    )
    assert token.encode() not in raw
    assert unb64u(token)
