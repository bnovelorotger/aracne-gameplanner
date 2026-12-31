"""Synthetic S2 serving checks. Never load a private artifact in tests."""

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from nexus_data_core.fearless_risk import StandardHybrid, StandardInput, active
from pydantic import ValidationError


def sample(value: float) -> list[float]:
    return [value, 0, 0, value] + [0] * 13


def test_standard_hybrid_snapshot_and_order(tmp_path: Path) -> None:
    db = tmp_path / "fixture.db"
    db.write_bytes(b"fixture")
    stat = db.stat()
    model = StandardHybrid(
        protocol="DI-03C-S2-hybrid",
        origin="real",
        authorization="DI-03C docs/data-license.md",
        catalog=(stat.st_ino, stat.st_size, stat.st_mtime_ns),
        pick=[0, 1] + [0] * 33,
        ban=[0, 0, 0, 0, 1] + [0] * 30,
    )
    path = tmp_path / "standard.json"
    path.write_text(model.model_dump_json())
    assert active(path, db) is None
    assert active(path, db, StandardHybrid) == model
    for p, b in [(True, True), (True, False), (False, True)]:

        def rank(values: list[float], p: bool = p, b: bool = b) -> list[int]:
            return model.order(StandardInput(pick=p, ban=b, rows=[sample(v) for v in values]))

        assert rank([0]) == [0]
        assert rank([0, 1]) == [0, 1]
        assert rank([0, 1, 2]) == [0, 2, 1]
        assert rank([0, 0.1, 0.2, 1, 1, 0.4]) == [0, 3, 4, 1, 2, 5]
        assert rank([2, 0.1, 0.2, 1, 1, 0.4]) == [0, 3, 4, 1, 2, 5]
    wal = Path(str(db) + "-wal")
    wal.write_bytes(b"pending")
    assert active(path, db, StandardHybrid) is None
    wal.unlink()
    db.write_bytes(b"changed")
    os.utime(db, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
    assert active(path, db, StandardHybrid) is None


def test_standard_rejects_prior_actions_and_demo(client: TestClient) -> None:
    with pytest.raises(ValidationError):
        StandardInput(pick=True, ban=True, rows=[[1.0] * 17])
    for prefix in ("demo", "enrichment"):
        assert (
            client.post(
                f"/{prefix}/draft/v1/standard-risk", json=dict(pick=True, ban=False, rows=[sample(0)])
            ).status_code
            == 404
        )


def test_standard_route_fail_closed(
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
    weights = tmp_path / "weights.json"
    model_file = tmp_path / "standard.json"
    monkeypatch.setattr(routes, "CANONICAL_DATABASE", db)
    monkeypatch.setattr(routes, "STANDARD_RISK_FILE", model_file)
    monkeypatch.setattr(routes, "URGENCY_FILE", weights)
    path = "/enrichment/draft/v1/standard-risk"
    body = dict(pick=True, ban=False, rows=[sample(v) for v in (0, 1, 2, 3)])
    catalog = (stat.st_ino, stat.st_size, stat.st_mtime_ns)
    assert client.post(path, json=body).status_code == 409
    model_file.write_text(
        StandardHybrid(
            protocol="DI-03C-S2-hybrid",
            origin="real",
            authorization="DI-03C docs/data-license.md",
            catalog=catalog,
            pick=[0, 1] + [0] * 33,
            ban=[0] * 35,
        ).model_dump_json()
    )
    assert client.post(path, json=body).status_code == 409
    weights.write_text(routes.UrgencyRanking(catalog=catalog, weights=(1, 1, 1, 1, 0)).model_dump_json())
    response = client.post(path, json=body)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"origin": "real", "order": [0, 3, 2, 1]}
    assert client.post(path, json=body | {"rows": [[1] * 17]}).status_code == 422
    leader = tmp_path / "leader.json"
    monkeypatch.setattr(routes, "STANDARD_LEADER_FILE", leader)
    extra = [[0] * 26 for _ in range(4)]
    extra[1][2] = 1
    request = body | {"extra": extra}
    assert client.post(path, json=request).json() == response.json()
    assert client.post(path, json=body | {"extra": extra[:3]}).status_code == 422
    flags = [0] * 20 + [1] + [0] * 66
    leader.write_text(
        routes.StandardLeaders(
            protocol="DI-03C-S3",
            origin="real",
            authorization="DI-03C docs/data-license.md",
            catalog=catalog,
            pick=flags,
            ban=flags,
            mixed=[0] * 5 + [1] + [0] * 15,
        ).model_dump_json()
    )
    for name in ("pick", "ban", "mixed"):
        req = request | {"pick": name != "ban", "ban": name != "pick"}
        ranked = client.post(path, json=req)
        assert ranked.json() == {
            "origin": "real",
            "leader": name,
            "order": [1, 0, 2, 3] if name == "ban" else [1, 3, 2, 0],
        }
    assert client.post(path, json=body).json() == response.json()
    leader.write_text("invalid")
    assert client.post(path, json=request).json() == response.json()
    db.write_bytes(b"changed")
    os.utime(db, ns=(stat.st_atime_ns, stat.st_mtime_ns + 2_000_000_000))
    assert client.post(path, json=body).status_code == 409
