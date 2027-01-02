import json
import secrets
import time
from pathlib import Path

import pytest
from nexus_gateway.render import configure_passes, provision
from nexus_gateway.review import ReviewStore
from nexus_gateway.snapshot import restore
from nexus_gateway.store import digest


def test_grants_and_expired_codes(tmp_path: Path) -> None:
    store = ReviewStore(tmp_path, "https://review.test")
    code = secrets.token_urlsafe(24)
    expired = secrets.token_urlsafe(24)
    now = int(time.time())
    configure_passes(store, json.dumps({digest(code).hex(): now + 60, digest(expired).hex(): now - 1}))
    assert store.sign_in(code, None)
    assert not store.sign_in(expired, None)
    with pytest.raises(ValueError):
        configure_passes(store, json.dumps({digest(expired).hex(): now + 70 * 86400}))


def test_unconfigured_and_partial(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ("REVIEW_SHA256", "REVIEW_SNAPSHOT_URL", "REVIEW_PASSES"):
        monkeypatch.delenv(key, raising=False)
    store = ReviewStore(tmp_path, "https://review.test")
    provision(tmp_path, store)
    assert not store.active()
    monkeypatch.setenv("REVIEW_SHA256", "0" * 64)
    monkeypatch.setenv("REVIEW_SNAPSHOT_URL", "http://example.test")
    with pytest.raises(ValueError, match="HTTPS"):
        provision(tmp_path, store)


def test_tampered_snapshot_is_rejected_before_extraction(tmp_path: Path) -> None:
    bundle = tmp_path / "test.zip"
    bundle.write_bytes(b"changed")
    with pytest.raises(ValueError, match="digest"):
        restore(bundle, "0" * 64, tmp_path / "models")
    assert not (tmp_path / "models").exists()


def test_direct_gateway_limits(tmp_path: Path) -> None:
    import httpx
    from nexus_gateway.app import create_app
    from nexus_gateway.config import GatewayConfig
    from starlette.testclient import TestClient

    origin = "https://review.test"
    store = ReviewStore(tmp_path, origin)
    config = GatewayConfig(tmp_path, origin)
    app = create_app(
        config,
        review=store,
        draft_only=True,
        public_summary=True,
        transport=httpx.MockTransport(lambda req: httpx.Response(200, text="summary")),
    )
    with TestClient(app, base_url=origin) as client:
        assert client.get("/").url.path == "/draft/preparation"
        assert client.get("/auth/login").url.path == "/draft/preparation"
        assert client.post("/auth/review").status_code == 405
        prefix = "/api/enrichment/draft/v1/"
        assert client.post(prefix + "options").status_code == 403
        client.headers.update({"origin": origin})
        assert client.post(prefix + "options").status_code == 200
        assert client.post(prefix + "evidence").status_code == 404
        assert client.get("/api/enrichment/matches").status_code == 404


def test_authenticated_release(tmp_path: Path) -> None:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from nexus_gateway.release import decrypt

    key = AESGCM.generate_key(bit_length=256)
    nonce = secrets.token_bytes(12)
    path = tmp_path / "input"
    path.write_bytes(nonce + AESGCM(key).encrypt(nonce, b"example", None))
    decrypt(path, tmp_path / "output", key)
    assert (tmp_path / "output").read_bytes() == b"example"
    with pytest.raises(InvalidTag):
        decrypt(path, tmp_path / "wrong", AESGCM.generate_key(bit_length=256))
