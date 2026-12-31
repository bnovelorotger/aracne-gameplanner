"""Private B12 endpoint and minimal synthetic scoring cases."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from nexus_api import draft_routes as routes
from nexus_api.main import app
from nexus_data_core.ban_clean import WIDTH, BanInput, BanModel, BanPhase, Regression


def phase(sign: int) -> BanPhase:
    def fit(w: int) -> Regression:
        return Regression(
            mean=[0.0] * WIDTH, scale=[1.0] * WIDTH, weights=[float(w)] + [0.0] * (WIDTH - 1), intercept=0.0
        )

    return BanPhase(rival=fit(sign), conditional=fit(0), tie=fit(1))


def test_bans(client: TestClient, db_session, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = "/enrichment/draft/v1/ban-clean"
    rows = [[i] + [0] * (WIDTH - 1) for i in range(5)]
    body = dict(phase=1, rows=rows, costs=[-1, 0, 1, 2, 3])
    assert client.post("/demo/draft/v1/ban-clean", json=body).status_code == 404
    assert client.post(path, json=body).status_code == 404
    engine = db_session.get_bind()

    def source():
        with engine.connect() as conn:
            yield conn

    app.dependency_overrides[routes.canonical] = source
    monkeypatch.setattr(routes, "canonical_serving_pool", lambda: engine)
    db = tmp_path / "fixture.db"
    db.write_bytes(b"fixture")
    stat = db.stat()
    model = tmp_path / "model.json"
    monkeypatch.setattr(routes, "CANONICAL_DATABASE", db)
    monkeypatch.setattr(routes, "BAN_FILE", model)
    monkeypatch.setattr(routes, "cost_limits", lambda: (3, 6))
    assert client.post(path, json=body).status_code == 409
    artifact = BanModel(
        version="DI-03A-B12",
        origin="real",
        authorization="DI-03A docs/data-license.md",
        catalog=(stat.st_ino, stat.st_size, stat.st_mtime_ns),
        phases=(phase(1), phase(-1)),
    )
    model.write_text(artifact.model_dump_json())
    response = client.post(path, json=body)
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == dict(origin="real", model="B12", order=[3, 2, 1])
    assert client.post(path, json=body | {"phase": 2}).json()["order"] == [0, 1, 2]
    assert client.post(path, json=body | {"costs": [3] * 5}).json()["order"] == []
    for invalid in (dict(phase=3), dict(costs=[3]), dict(rows=[[1]]), dict(costs=[4] * 5), dict(extra=1)):
        assert client.post(path, json=body | invalid).status_code == 422
    db.write_bytes(b"changed catalog")
    assert client.post(path, json=body).status_code == 409


def test_tie_break_and_joint_cost() -> None:
    m = phase(0)
    x = [[i] + [0] * (WIDTH - 1) for i in range(4)]
    assert m.rank(BanInput(phase=1, rows=x, costs=[-1] * 4)) == [3, 2, 1]
    m.conditional = m.tie
    assert m.rank(BanInput(phase=1, rows=x, costs=[-1] * 4)) == [3, 0, 1]
