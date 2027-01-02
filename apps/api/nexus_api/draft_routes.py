"""Draft Intelligence reads under the same source and retention gates as Explorer."""

import asyncio
import os
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Annotated, Literal
from zlib import compress, decompress

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi import Request as HTTPRequest
from nexus_data_core.ban_clean import BanInput, load_bans
from nexus_data_core.config import get_settings
from nexus_data_core.draft_contract import (
    Context,
    Evidence,
    EvidenceRequest,
    LineupMenu,
    Options,
    Report,
    Request,
)
from nexus_data_core.draft_preparation import StaleEvidence, evidence, lineup_choices, prepare
from nexus_data_core.draft_source import InvalidSelection, Observation, ban_meta, observations, options
from nexus_data_core.fearless_risk import (
    FearlessHybrid,
    FearlessInput,
    RiskModel,
    StandardHybrid,
    StandardInput,
    StandardLeaders,
    active,
    load_artifact,
)
from nexus_data_core.storage.database import get_session
from nexus_data_core.storage.enrichment_pilot import (
    CANONICAL_DATABASE,
    CANONICAL_MODE,
    canonical_serving_pool,
)
from pydantic import BaseModel, Field, TypeAdapter, ValidationError
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

from nexus_api.draft_memo import DraftMemo, draft_memo
from nexus_api.enrichment_routes import scoped_connection
from nexus_api.public_draft import summarize

PUBLIC = os.getenv("ARACNE_PUBLIC_SUMMARIES") == "1"

router = APIRouter(tags=["draft preparation"])
_HISTORY = TypeAdapter(list[Observation])

Weight = Annotated[float, Field(ge=0, le=100, strict=True)]
MODEL_HOME = Path(os.getenv("NEXUS_MODEL_HOME", Path(__file__).resolve().parents[3] / "out"))
URGENCY_FILE = MODEL_HOME / "urgency-study" / "active-v1.json"
COST_FILE = MODEL_HOME / "split-study" / "active-cost-v1.json"


FEARLESS_COST_FILE = COST_FILE.parents[1] / "fearless-study/2026-rules/active-cost-v1.json"


FEARLESS_RISK_FILE = FEARLESS_COST_FILE.with_name("active-risk-v1.json")
FEARLESS_HYBRID_FILE = FEARLESS_RISK_FILE.with_name("active-hybrid-v1.json")
STANDARD_LEADER_FILE = COST_FILE.parent / "leader" / "active-v1.json"
STANDARD_RISK_FILE = COST_FILE.parent / "hybrid" / "active-risk-v1.json"


BAN_FILE = COST_FILE.parents[1] / "ban-study/clean/active-v1.json"


class CostBands(BaseModel):
    catalog: tuple[int, int, int]
    limits: tuple[Annotated[int, Field(strict=True, ge=0)], Annotated[int, Field(strict=True, ge=1)]]


class FearlessCostBands(CostBands):
    version: Literal["DI-03C-F2"]
    origin: Literal["real"]
    authorization: Literal["DI-03C docs/data-license.md"]
    rule: Literal["repeated-depth-v1"]


def fearless_cost_limits() -> tuple[int, int] | None:
    limits = _limits(FEARLESS_COST_FILE, FearlessCostBands)
    return limits if limits == (3, 6) else None


def cost_limits() -> tuple[int, int] | None:
    """Keep cost adoption independent of the Pick Risk artifact."""
    return _limits(COST_FILE, CostBands)


def _limits(path: Path, schema: type[CostBands]) -> tuple[int, int] | None:
    try:
        bands = schema.model_validate_json(path.read_bytes())
        wal = CANONICAL_DATABASE.with_name(CANONICAL_DATABASE.name + "-wal")
        if wal.exists() and wal.stat().st_size:
            return None
        stat = CANONICAL_DATABASE.stat()
        if (
            bands.catalog == (stat.st_ino, stat.st_size, stat.st_mtime_ns)
            and bands.limits[0] < bands.limits[1]
        ):
            return bands.limits
    except (OSError, ValidationError):
        pass
    return None


class UrgencyRanking(BaseModel):
    catalog: tuple[int, int, int]
    weights: tuple[Weight, Weight, Weight, Weight, Weight]


def urgency_weights() -> tuple[float, float, float, float, float] | None:
    """Private, snapshot-bound ranking. Missing or stale calibration falls back to v1."""
    try:
        ranking = UrgencyRanking.model_validate_json(URGENCY_FILE.read_bytes())
        wal = CANONICAL_DATABASE.with_name(CANONICAL_DATABASE.name + "-wal")
        if wal.exists() and wal.stat().st_size:
            return None
        stat = CANONICAL_DATABASE.stat()
        if ranking.catalog == (stat.st_ino, stat.st_size, stat.st_mtime_ns):
            return ranking.weights
    except (OSError, ValidationError):
        pass
    return None


def canonical() -> Iterator[Connection]:
    if get_settings().environment != CANONICAL_MODE:
        raise HTTPException(404, "Canonical history is unavailable")
    yield from scoped_connection(lane="rank")


async def draft_slot(request: HTTPRequest) -> AsyncIterator[None]:
    # Queue before taking a thread or a DB connection. FastAPI serves one event loop per worker.
    state = request.app.state
    if not hasattr(state, "draft_lock"):
        state.draft_lock = asyncio.Lock()
    lock = state.draft_lock
    try:
        await asyncio.wait_for(lock.acquire(), timeout=65)
    except TimeoutError:
        raise HTTPException(503, "Preparation busy. Retry shortly.") from None
    try:
        if await request.is_disconnected():
            raise HTTPException(499, "Request cancelled")
        yield
    finally:
        lock.release()


def draft_reader(_: Annotated[None, Depends(draft_slot)]) -> Iterator[Connection]:
    if get_settings().environment != CANONICAL_MODE:
        raise HTTPException(404, "Canonical history is unavailable")
    yield from scoped_connection(lane="draft")


def demo_mode() -> None:
    if get_settings().environment not in ("development", "test", "synthetic"):
        raise HTTPException(404, "Synthetic draft is unavailable")


def synthetic(
    _: Annotated[None, Depends(demo_mode)], session: Annotated[Session, Depends(get_session)]
) -> Connection:
    return session.connection()


def routes(prefix: str, *, demo: bool) -> None:
    source = synthetic if demo else canonical
    Read = Annotated[Connection, Depends(source)]
    HistoryRead = Annotated[Connection, Depends(synthetic if demo else draft_reader)]
    group = APIRouter(prefix=prefix)

    def verify(conn: Connection, version: int | None, *, draft: bool = False) -> None:
        if not demo:
            # data_version is comparable only on the same connection, after leaving the snapshot.
            conn.rollback()
            if (
                conn.engine is not (canonical_serving_pool("draft") if draft else canonical_serving_pool())
                or version != conn.exec_driver_sql("PRAGMA data_version").scalar_one()
            ):
                raise HTTPException(409, "The catalog changed. Refresh preparation.")

    def snapshot(conn: Connection) -> int | None:
        return None if demo else int(conn.exec_driver_sql("PRAGMA data_version").scalar_one())

    def private_json(raw: bytes) -> Response:
        return Response(raw, media_type="application/json", headers={"Cache-Control": "no-store"})

    @group.post("/options", name=f"{prefix}-options", response_model=Options)
    def available(body: Request, conn: HistoryRead, response: Response) -> Options | Response:
        response.headers["Cache-Control"] = "no-store"
        version = snapshot(conn)
        memo = draft_memo(conn, version)
        if memo is None:
            result = options(conn, demo=demo)
            verify(conn, version, draft=True)
            return result
        raw = memo.get("options")
        if raw is None:
            raw = options(conn, demo=False).model_dump_json().encode()
            memo.put("options", raw)
        verify(conn, version, draft=True)
        return private_json(raw)

    def read(
        conn: Connection,
        ctx: Context,
        query: EvidenceRequest | None = None,
        *,
        enabled: bool = False,
        memo: DraftMemo | None = None,
    ) -> Report | Evidence:
        try:
            # Evidence still rebuilds its index and validates the stamp and selector.
            # Only reuse the exact normalized cohort from a checked preparation.
            cohort_key = "cohort:" + ctx.model_dump_json()
            saved = memo.get(cohort_key) if memo and query else None
            if saved is not None:
                history = _HISTORY.validate_json(decompress(saved))
            else:
                history = observations(conn, ctx, demo=demo)
            report, index = prepare(ctx, history, "synthetic" if demo else "real")
            if enabled:
                report.ban_b12 = True
                report.ban_meta = ban_meta(conn, report.context, history)
            if memo and not query and not PUBLIC:
                # The UI sends report.context with the resolved reference patch.
                resolved = "cohort:" + report.context.model_dump_json()
                memo.put(resolved, compress(_HISTORY.dump_json(history), level=1))
            return evidence(query, report, index) if query else report
        except InvalidSelection as error:
            raise HTTPException(422, str(error)) from None
        except StaleEvidence as error:
            raise HTTPException(409, str(error)) from None

    @group.post("/lineups", name=f"{prefix}-lineups", response_model=LineupMenu)
    def lineups(body: Context, conn: HistoryRead, response: Response) -> LineupMenu:
        response.headers["Cache-Control"] = "no-store"
        version = snapshot(conn)
        try:
            games = observations(conn, body, demo=demo)
        except InvalidSelection as error:
            raise HTTPException(422, str(error)) from None
        result = LineupMenu(
            origin="synthetic" if demo else "real",
            own=lineup_choices(body, (g for g in games if g.team == body.own_id)),
            rival=lineup_choices(body, (g for g in games if g.team == body.rival_id)),
        )
        verify(conn, version, draft=True)
        return result

    @group.post("/preparation", name=f"{prefix}-preparation", response_model=Report)
    def preparation(body: Context, conn: HistoryRead, response: Response) -> Report | Response:
        response.headers["Cache-Control"] = "no-store"
        version = snapshot(conn)
        memo = draft_memo(conn, version)
        weights = None if demo else urgency_weights()
        limits = None if demo else cost_limits()
        fearless = None if demo else fearless_cost_limits()
        standard = (
            weights is not None and active(STANDARD_RISK_FILE, CANONICAL_DATABASE, StandardHybrid) is not None
        )
        risk = not demo and active(FEARLESS_RISK_FILE, CANONICAL_DATABASE) is not None
        enabled = limits == (3, 6) and load_bans(BAN_FILE, CANONICAL_DATABASE) is not None
        # Re-evaluate every served flag on every request, including artifact withdrawal.
        key = repr((weights, limits, fearless, standard, risk, enabled)) + body.model_dump_json()
        if memo:
            cached = memo.get(key)
            if cached is not None:
                verify(conn, version, draft=True)
                return private_json(decompress(cached))
        result = read(conn, body, enabled=enabled, memo=memo)
        assert isinstance(result, Report)
        result.urgency_weights = weights
        result.cost_limits = limits
        result.fearless_cost_limits = fearless
        result.standard_hybrid = standard
        result.fearless_risk = risk
        if PUBLIC:
            summarize(result)
        if memo:
            raw = result.model_dump_json().encode()
            # Several full reports can otherwise evict each other before their
            # evidence requests reach the reader. Keep HTTP output unchanged.
            if len(raw) <= memo.MAX_BYTES:
                memo.put(key, compress(raw, level=1))
            verify(conn, version, draft=True)
            return private_json(raw)
        verify(conn, version, draft=True)
        return result

    if not demo:

        @group.post("/ban-clean", name="ban-clean")
        def ban_clean(body: BanInput, conn: Read, response: Response) -> dict:
            response.headers["Cache-Control"] = "no-store"
            version = snapshot(conn)
            model = load_bans(BAN_FILE, CANONICAL_DATABASE)
            if model is None or cost_limits() != (3, 6):
                raise HTTPException(409, "B12 unavailable")
            order = model.rank(body)
            verify(conn, version)
            return {"origin": "real", "model": "B12", "order": order}

        @group.post("/standard-risk", name="standard-risk")
        def standard_rank(body: StandardInput, conn: Read, response: Response) -> dict:
            response.headers["Cache-Control"] = "no-store"
            version = snapshot(conn)
            model = load_artifact(STANDARD_RISK_FILE, CANONICAL_DATABASE, StandardHybrid)
            if model is None or urgency_weights() is None:
                raise HTTPException(409, "Standard hybrid unavailable")
            if body.extra is not None:
                leaders = load_artifact(STANDARD_LEADER_FILE, CANONICAL_DATABASE, StandardLeaders)
                if leaders is not None:
                    mode, order = leaders.rank(body, model)
                    verify(conn, version)
                    return {"origin": "real", "order": order, "leader": mode}
            order = model.order(body)
            verify(conn, version)
            return {"origin": "real", "order": order}

        @group.post("/fearless-risk", name="fearless-risk")
        def rank(body: FearlessInput, conn: Read, response: Response) -> dict:
            response.headers["Cache-Control"] = "no-store"
            version = snapshot(conn)
            model = load_artifact(FEARLESS_RISK_FILE, CANONICAL_DATABASE, RiskModel)
            if model is None:
                raise HTTPException(409, "Fearless ranking unavailable")
            result = {"origin": "real"}
            if body.extra is not None:
                hybrid = load_artifact(FEARLESS_HYBRID_FILE, CANONICAL_DATABASE, FearlessHybrid)
                standard = load_artifact(STANDARD_LEADER_FILE, CANONICAL_DATABASE, StandardLeaders)
                if hybrid is not None and standard is not None:
                    leader, order = hybrid.rank(body, model, standard)
                    if leader:
                        result["leader"] = leader
                    verify(conn, version)
                    return {**result, "order": order}
            order = model.order(body)
            verify(conn, version)
            return {**result, "order": order}

    @group.post("/evidence", name=f"{prefix}-evidence")
    def examples(body: EvidenceRequest, conn: HistoryRead, response: Response) -> Evidence:
        response.headers["Cache-Control"] = "no-store"
        version = snapshot(conn)
        if PUBLIC:
            raise HTTPException(404, 'Individual games are private')
        result = read(conn, body.context, body, memo=draft_memo(conn, version))
        verify(conn, version, draft=True)
        assert isinstance(result, Evidence)
        return result

    router.include_router(group)


routes("/enrichment/draft/v1", demo=False)
routes("/demo/draft/v1", demo=True)
