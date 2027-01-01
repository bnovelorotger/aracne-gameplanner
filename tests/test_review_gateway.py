"""Disposable review identities and mocked services. No host configuration."""

import json
from pathlib import Path

import httpx
import pytest
from nexus_gateway.app import COOKIE, create_app
from nexus_gateway.config import GatewayConfig
from nexus_gateway.review import IDLE, LIFETIME, REVIEW_COOKIE, ReviewStore
from nexus_gateway.review_cli import configuration
from starlette.testclient import TestClient

ORIGIN = "https://review.test"


def test_review_host_is_separate(tmp_path: Path) -> None:
    (tmp_path / "remote.json").write_text(json.dumps({"origin": "https://owner.test"}))
    for bad in ("https://owner.test", "http://review.test", "https://review.test/path"):
        with pytest.raises(ValueError):
            configuration(tmp_path, bad)
    config = configuration(tmp_path, ORIGIN)
    assert config.port == 3382 and config.home == tmp_path / "judges"
    with pytest.raises(ValueError):
        create_app(config, review=ReviewStore(tmp_path, "https://other.test"))


def test_review_expiry_and_isolation(tmp_path: Path) -> None:
    now = 100.0
    store = ReviewStore(tmp_path, ORIGIN, lambda: now)
    for expiry in [now, now - 1, now + 61 * 86400]:
        with pytest.raises(ValueError):
            store.issue(expiry)
    label, code = store.issue(now + 2 * LIFETIME)
    _, short = store.issue(now + 60)
    first = store.sign_in(code, None)
    second = store.sign_in(short, None)
    assert first and second and store.valid(first) and store.valid(second)
    other = ReviewStore(tmp_path, "https://other.test", lambda: now)
    assert not other.valid(first) and not other.sign_in(code, None)
    now += 60
    assert not store.valid(second) and not store.sign_in(short, None)
    assert store.active() == [(label, 100 + 2 * LIFETIME)]
    now += IDLE
    assert not store.valid(first)
    token = store.sign_in(code, None)
    assert token
    for _ in range(LIFETIME // 600 - 1):
        now += 600
        assert store.valid(token)
    now += 600
    assert not store.valid(token)
    assert code.encode() not in store.path.read_bytes() and token.encode() not in store.path.read_bytes()


def test_review_routes_and_revocation(tmp_path: Path) -> None:
    config = GatewayConfig(tmp_path, ORIGIN)
    store = ReviewStore(tmp_path, ORIGIN)
    first, code = store.issue(store.clock() + 300)
    _, independent = store.issue(store.clock() + 300)
    headers = {"origin": ORIGIN}
    path = "/api/enrichment/draft/v1/options"

    def upstream(request: httpx.Request) -> httpx.Response:
        assert "cookie" not in request.headers and "authorization" not in request.headers
        return httpx.Response(200, json={"origin": "synthetic"})

    app = create_app(config, review=store, transport=httpx.MockTransport(upstream))
    with TestClient(app, base_url=ORIGIN) as client:
        assert not config.database.exists()
        client.cookies.set(COOKIE, code)
        assert client.get("/draft/preparation", headers={"accept": "text/html"}).url.path == "/auth/login"
        assert client.post(path, headers=headers, json={}).status_code == 401
        assert client.get("/auth/enroll").status_code == 404
        assert client.post("/auth/pin", headers=headers, json={}).status_code == 404
        assert client.post("/auth/register/options", headers=headers, json={}).status_code == 404
        assert client.post("/auth/review", json={"code": code}).status_code == 403
        assert client.post("/auth/review", headers=headers, json={"code": 1}).status_code == 401
        login = client.post("/auth/review", headers=headers, json={"code": code})
        assert login.status_code == 200 and code not in login.text
        assert all(flag in login.headers["set-cookie"] for flag in ("Secure", "HttpOnly", REVIEW_COOKIE))
        token = client.cookies[REVIEW_COOKIE]
        assert client.post(path, json={}).status_code == 403
        assert client.get("/api/catalog/status").status_code == 404
        response = client.post(path, headers=headers, json={})
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        another = store.sign_in(independent, None)
        assert another and store.revoke(first)
        assert not store.valid(token) and store.valid(another)
        assert client.post(path, headers=headers, json={}).status_code == 401
        assert client.post("/auth/review", headers=headers, json={"code": code}).status_code == 401
        assert client.post("/auth/review", headers=headers, json={"code": independent}).is_success
        assert client.post("/auth/logout", headers=headers, follow_redirects=False).status_code == 303
        assert client.post(path, headers=headers, json={}).status_code == 401
        assert store.valid(another)


def test_review_rate_limit(tmp_path: Path) -> None:
    review = ReviewStore(tmp_path, ORIGIN)
    app = create_app(GatewayConfig(tmp_path, ORIGIN), review=review, attempts_per_minute=1)
    with TestClient(app, base_url=ORIGIN) as client:
        for expected in [401, 429]:
            response = client.post("/auth/review", headers={"origin": ORIGIN}, json={"code": "invalid"})
            assert response.status_code == expected


def test_draft_only_excludes_catalog(tmp_path: Path) -> None:
    config = GatewayConfig(tmp_path, ORIGIN)
    review = ReviewStore(tmp_path, ORIGIN)
    with pytest.raises(ValueError):
        create_app(config, draft_only=True)
    _, code = review.issue(review.clock() + 300)
    transport = httpx.MockTransport(lambda request: httpx.Response(200, text="ok"))
    app = create_app(config, review=review, draft_only=True, transport=transport)
    with TestClient(app, base_url=ORIGIN, headers={"origin": ORIGIN}) as client:
        assert client.post("/auth/review", json={"code": code}).status_code == 200
        assert client.get("/explorer", follow_redirects=False).headers["location"] == "/draft/preparation"
        assert client.get("/draft/preparation").status_code == 200
        for path in ["matches", "matches/1", "series/2", "filters", "role-coverage"]:
            assert client.get("/api/enrichment/" + path).status_code == 404
        for action in ["options", "preparation", "lineups", "evidence", "ban-clean", "fearless-risk"]:
            assert client.post("/api/enrichment/draft/v1/" + action, json={}).status_code == 200
