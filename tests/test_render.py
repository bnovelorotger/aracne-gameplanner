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
