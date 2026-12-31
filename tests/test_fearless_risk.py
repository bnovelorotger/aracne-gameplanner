"""Private serving checks using synthetic feature vectors."""

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from nexus_data_core.fearless_risk import RiskInput, RiskModel, active
from pydantic import ValidationError


def test_fearless_inference(tmp_path: Path) -> None:
    db = tmp_path / "fixture.db"
    db.write_bytes(b"fixture")
    stat = db.stat()
    model = RiskModel(
        protocol="DI-03C-F4-sum",
        origin="real",
        authorization="DI-03C docs/data-license.md",
        catalog=(stat.st_ino, stat.st_size, stat.st_mtime_ns),
        pick=[0, 1] + [0] * 33,
        ban=[0, -2] + [0] * 33,
    )
    path = tmp_path / "model.json"
    assert active(path, db) is None
    path.write_text(model.model_dump_json())
    assert active(path, db) == model
    rows = [[0.0] * 17, [0.001] + [0.0] * 16, [0.0] * 17]
    assert model.order(RiskInput(rows=rows, pick=True, ban=False)) == [1, 0, 2]
    assert model.order(RiskInput(rows=rows, pick=False, ban=True)) == [0, 2, 1]
    assert model.order(RiskInput(rows=rows, pick=True, ban=True)) == [0, 2, 1]
    wal = Path(str(db) + "-wal")
    wal.write_bytes(b"pending")
    assert active(path, db) is None
    wal.unlink()
    # Same size, deterministic timestamp drift even on coarse filesystems.
    db.write_bytes(b"changed")
    os.utime(db, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
    assert active(path, db) is None
    path.write_text("{}")
    assert active(path, db) is None


def test_fearless_payload_and_private_only(client: TestClient) -> None:
    body = dict(pick=True, ban=False, rows=[[0] * 17])
    for change in (
        dict(pick=False),
        dict(rows=[[0] * 16]),
        dict(rows=[[float("nan")] * 17]),
        dict(rows=[[0] * 17] * 201),
        dict(ban="true"),
        dict(extra=1),
    ):
        with pytest.raises(ValidationError):
            RiskInput.model_validate(body | change)
    for mode in ("demo", "enrichment"):
        assert client.post(f"/{mode}/draft/v1/fearless-risk", json=body).status_code == 404


def test_f6_private_route(
    client: TestClient, db_session, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from nexus_api import draft_routes as routes
    from nexus_api.main import app

    engine = db_session.get_bind()

    def source():
        with engine.connect() as conn:
            yield conn

    app.dependency_overrides[routes.canonical] = source
    monkeypatch.setattr(routes, "canonical_serving_pool", lambda: engine)
    db = tmp_path / "fixture.db"
    db.write_bytes(b"fixture")
    stat = db.stat()
    for name in ("FEARLESS_RISK_FILE", "FEARLESS_HYBRID_FILE", "STANDARD_LEADER_FILE"):
        monkeypatch.setattr(routes, name, tmp_path / name)
    monkeypatch.setattr(routes, "CANONICAL_DATABASE", db)
    meta = dict(
        origin="real",
        authorization="DI-03C docs/data-license.md",
        catalog=(stat.st_ino, stat.st_size, stat.st_mtime_ns),
    )
    path = "/enrichment/draft/v1/fearless-risk"
    body = dict(pick=True, ban=False, rows=[[i] + [0] * 16 for i in range(5)])
    extra = [[0] * 26 for _ in range(5)]
    extra[1][2] = 1
    extra[0][0] = 1
    request = body | dict(game=1, extra=extra)
    assert client.post(path, json=request).status_code == 409
    coeff = [0, 1] + [0] * 33
    routes.FEARLESS_RISK_FILE.write_text(
        RiskModel.model_validate(
            dict(**meta, protocol="DI-03C-F4-sum", pick=coeff, ban=coeff)
        ).model_dump_json()
    )
    baseline = {"origin": "real", "order": [4, 3, 2, 1, 0]}
    assert client.post(path, json=body).json() == baseline
    assert client.post(path, json=request).json() == baseline
    flags = [0] * 20 + [1] + [0] * 66
    routes.STANDARD_LEADER_FILE.write_text(
        routes.StandardLeaders.model_validate(
            dict(**meta, protocol="DI-03C-S3", pick=flags, ban=flags, mixed=[0] * 5 + [1] + [0] * 15)
        ).model_dump_json()
    )
    routes.FEARLESS_HYBRID_FILE.write_text(
        routes.FearlessHybrid.model_validate(
            dict(
                **meta,
                protocol="DI-03C-F6",
                decision="owner-ranking-only-brier-exception",
                pick=[0] * 18 + [1] + [0] * 68,
            )
        ).model_dump_json()
    )
    for pick, ban in ((True, False), (False, True), (True, True)):
        action = request | dict(pick=pick, ban=ban)
        first = client.post(path, json=action)
        assert first.headers["cache-control"] == "no-store"
        assert first.json() == dict(origin="real", leader="opener", order=[1, 4, 3, 2, 0])
        later = client.post(path, json=action | dict(game=2))
        assert later.json() == (
            baseline if ban else dict(origin="real", leader="refit", order=[0, 4, 3, 2, 1])
        )
    for change in (
        dict(game=0),
        dict(game=6),
        dict(game=True),
        dict(game=None),
        dict(extra=extra[:3]),
        dict(extra=[[0] * 25] * 5),
        dict(rows=[[1] * 17] * 5),
    ):
        assert client.post(path, json=request | change).status_code == 422
    routes.FEARLESS_HYBRID_FILE.write_text("{}")
    assert client.post(path, json=request).json() == baseline
    db.write_bytes(b"changed")
    os.utime(db, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
    assert client.post(path, json=request).status_code == 409
