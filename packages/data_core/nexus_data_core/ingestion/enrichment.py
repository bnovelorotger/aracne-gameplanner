"""Gated, incremental enrichment of an isolated database."""

import hashlib
import hmac
import json
import re
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

import httpx
import sqlalchemy as sa
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError

from nexus_data_core.config import Settings
from nexus_data_core.ingestion.catalog_source import PROVIDER
from nexus_data_core.ingestion.enrichment_adapter import (
    Batch,
    Bindings,
    EnrichmentInputError,
    adapt,
    required_object,
)
from nexus_data_core.ingestion.enrichment_diagnostics import analyze
from nexus_data_core.ingestion.enrichment_queries import (
    DIAGNOSTIC_PROJECTIONS,
    OBJECTIVES_PARTICIPATION,
    PROJECTIONS,
    QUERY_VERSION,
    TEAM_COMPATIBILITY,
    Projection,
)
from nexus_data_core.ingestion.grid_client import GridClient, GridClientError, GridGraphQLError
from nexus_data_core.ingestion.historical_compatibility import BUNDLES, CompatibleSelection, select_bundle
from nexus_data_core.models import (
    CatalogSuppression,
    Champion,
    Game,
    GamePlayer,
    GameTeam,
    Player,
    Series,
    SeriesTeam,
    Team,
    Tournament,
)
from nexus_data_core.models import enrichment as m
from nexus_data_core.models import history as h
from nexus_data_core.storage.catalog import catalog_home

Payload = dict[str, Any]
Fetcher = Callable[[Projection, str], Awaitable[Payload | CompatibleSelection]]
CENTRAL_URL = "https://api-op.grid.gg/central-data/graphql"
STATE_URL = "https://api-op.grid.gg/live-data-feed/series-state/graphql"
TERMINAL_ERRORS = {"access_denied", "rate_limited"}
AUTHORIZED_PROJECTIONS = PROJECTIONS | DIAGNOSTIC_PROJECTIONS


class EnrichmentError(RuntimeError):
    """Sanitized operator-facing diagnostic code."""


class Grant(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = False
    origin: Literal["real", "synthetic"] = "synthetic"
    provider: str = Field(min_length=1, max_length=32)
    retention_approved: bool = False
    approval_reference: str = Field(default="", max_length=255)
    expires_at: datetime
    series_ids: frozenset[str] = frozenset()
    projection_hashes: dict[str, str] = Field(default_factory=dict)
    team_compatibility_hashes: dict[str, str] = Field(default_factory=dict)
    historical_bundle_hashes: dict[str, str] = Field(default_factory=dict)
    attempt_budget: int = Field(default=0, ge=0)

    def fingerprint(self) -> str:
        parts = self.model_dump(mode="json", exclude={"series_ids", "approval_reference"})
        parts["series_ids"] = sorted(self.series_ids)
        parts["approval_reference"] = self.approval_reference
        for key in ("team_compatibility_hashes", "historical_bundle_hashes"):
            if not parts[key]:
                parts.pop(key)
        return content_digest(parts)


def content_digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def digest_subject(key: bytes, kind: str, external_id: str) -> str:
    return hmac.new(key, f"{kind}:{external_id}".encode(), hashlib.sha256).hexdigest()


def check_target(engine: Engine, root: Path | None, origin: str) -> None:
    if engine.name == "sqlite":
        name = engine.url.database
        if name in {None, "", ":memory:"} and origin == "synthetic":
            return
        if not name or root is None or engine.url.query:
            raise EnrichmentError("isolated_sqlite_file_required")
        target, boundary = Path(name).resolve(), root.resolve()
        if target.is_relative_to(catalog_home().resolve()) or not target.is_relative_to(boundary):
            raise EnrichmentError("catalog_or_unapproved_database")
        if not target.name.startswith("nexus_enrichment_"):
            raise EnrichmentError("enrichment_database_name_required")
    elif engine.name != "postgresql" or not (engine.url.database or "").startswith("nexus_enrichment_"):
        raise EnrichmentError("enrichment_database_name_required")
    elif engine.url.host not in {None, "localhost", "127.0.0.1", "::1"} or "host" in engine.url.query:
        raise EnrichmentError("local_enrichment_database_required")


@dataclass(frozen=True)
class Reservation:
    job_id: str
    token: str
    bindings: Bindings


class EnrichmentRunner:
    def __init__(
        self,
        engine: Engine,
        grant: Grant,
        *,
        suppression_key: bytes,
        root: Path | None = None,
        draft_targets: Mapping[tuple[str, str], str] | None = None,
        campaign_id: str | None = None,
    ) -> None:
        check_target(engine, root, grant.origin)
        if len(suppression_key) < 32:
            raise EnrichmentError("private_suppression_key_required")
        # Snapshot mutable grant inputs so another caller cannot expand them mid-run.
        self.grant = grant.model_copy(deep=True)
        self.engine = engine
        self.key = suppression_key
        self.targets = dict(draft_targets or {})
        self.campaign_id = campaign_id
        self.scope_table = h.campaign if campaign_id else m.scope
        self.scope_id = campaign_id if campaign_id else 1
        self.grant_hash = content_digest(
            (
                self.grant.fingerprint(),
                sorted(self.targets.items()),
                digest_subject(self.key, "scope", "nexus-enrichment"),
            )
        )

    def _approve(self, now: datetime) -> None:
        grant = self.grant
        if (
            not grant.enabled
            or not grant.retention_approved
            or not grant.approval_reference.strip()
            or grant.expires_at.utcoffset() is None
            or now >= grant.expires_at
            or not grant.series_ids
            or not grant.projection_hashes
            or grant.attempt_budget < 1
        ):
            raise EnrichmentError("enrichment_not_authorized")
        if any(
            group not in AUTHORIZED_PROJECTIONS or AUTHORIZED_PROJECTIONS[group].fingerprint != expected
            for group, expected in grant.projection_hashes.items()
        ):
            raise EnrichmentError("projection_not_authorized")
        if any(
            group not in grant.projection_hashes
            or group not in TEAM_COMPATIBILITY
            or TEAM_COMPATIBILITY[group].fingerprint != expected
            for group, expected in grant.team_compatibility_hashes.items()
        ):
            raise EnrichmentError("compatibility_projection_not_authorized")
        if any(
            name not in BUNDLES
            or BUNDLES[name].fingerprint != expected
            or name.removesuffix("_team") not in grant.projection_hashes
            for name, expected in grant.historical_bundle_hashes.items()
        ):
            raise EnrichmentError("historical_bundle_not_authorized")

    def initialize(self) -> None:
        """Bind an empty enrichment target to one explicit grant before dispatch."""
        self._approve(datetime.now(UTC))
        with self.engine.begin() as conn:
            scope = self.scope_table
            if conn.scalar(sa.select(scope.c.id).where(scope.c.id == self.scope_id)) is not None:
                raise EnrichmentError("enrichment_scope_already_initialized")
            if self.campaign_id:
                right = conn.scalar(
                    sa.select(h.retention.c.id).where(
                        h.retention.c.id == 1,
                        h.retention.c.provider == self.grant.provider,
                        h.retention.c.origin == self.grant.origin,
                        h.retention.c.revoked_at.is_(None),
                    )
                )
                if right is None:
                    raise EnrichmentError("history_retention_inactive")
                conn.execute(
                    scope.insert().values(
                        id=self.campaign_id,
                        retention_id=right,
                        grant_hash=self.grant_hash,
                        purpose="historical_enrichment",
                        status="active",
                        budget=self.grant.attempt_budget,
                        attempts=0,
                        started_at=datetime.now(UTC),
                        ends_at=self.grant.expires_at,
                    )
                )
                return
            conn.execute(
                m.scope.insert().values(
                    id=1,
                    provider=self.grant.provider,
                    origin=self.grant.origin,
                    grant_hash=self.grant_hash,
                    expires_at=self.grant.expires_at,
                    status="active",
                    attempts=0,
                )
            )

    def _lock(self, conn: Connection, *, administrative: bool = False) -> Any:
        if conn.dialect.name == "sqlite" and not conn.exec_driver_sql("PRAGMA foreign_keys").scalar():
            raise EnrichmentError("sqlite_foreign_keys_required")
        if not administrative:
            self._approve(datetime.now(UTC))
        scope = self.scope_table
        guards = [scope.c.id == self.scope_id, scope.c.grant_hash == self.grant_hash]
        if self.campaign_id:
            guards.append(
                sa.select(h.retention.c.id)
                .where(h.retention.c.id == scope.c.retention_id, h.retention.c.revoked_at.is_(None))
                .exists()
            )
        row = (
            conn.execute(scope.update().where(*guards).values(attempts=scope.c.attempts).returning(*scope.c))
            .mappings()
            .one_or_none()
        )
        if row is None or (not administrative and row["status"] != "active"):
            raise EnrichmentError("enrichment_scope_inactive")
        return row

    def _bindings(self, conn: Connection, external_id: str) -> Bindings:
        params = (
            Series.external_id == external_id,
            Series.provider == self.grant.provider,
            Series.data_origin == self.grant.origin,
            Series.status == "completed",
        )
        series = conn.execute(
            sa.select(Series.id, Tournament.id, Tournament.external_id)
            .join(Tournament, Series.tournament_id == Tournament.id)
            .where(*params)
        ).first()
        if not series:
            raise EnrichmentError("enrichment_series_not_in_target")
        series_id, stage_id, stage_external = series
        if (
            conn.scalar(
                sa.select(m.suppression.c.subject_digest).where(
                    m.suppression.c.subject_kind == "series",
                    m.suppression.c.subject_digest == digest_subject(self.key, "series", external_id),
                )
            )
            is not None
        ):
            raise EnrichmentError("series_suppressed")
        games = dict(
            conn.execute(
                sa.select(Game.external_id, Game.id).where(
                    Game.series_id == series_id,
                    Game.provider == self.grant.provider,
                    Game.data_origin == self.grant.origin,
                )
            ).all()
        )
        series_teams = dict(
            conn.execute(
                sa.select(Team.external_id, Team.id).join(SeriesTeam).where(SeriesTeam.series_id == series_id)
            ).all()
        )
        game_teams: dict[str, dict[str, str]] = {}
        game_players: dict[tuple[str, str], dict[str, str]] = {}
        for game_id, external, team_id in conn.execute(
            sa.select(GameTeam.game_id, Team.external_id, Team.id)
            .join(Team)
            .where(GameTeam.game_id.in_(games.values()))
        ):
            game_teams.setdefault(game_id, {})[external] = team_id
        players = {}
        for game_id, team_id, external, player_id in conn.execute(
            sa.select(GamePlayer.game_id, GamePlayer.team_id, Player.external_id, Player.id)
            .join(Player)
            .where(GamePlayer.game_id.in_(games.values()))
        ):
            game_players.setdefault((game_id, team_id), {})[external] = player_id
            players[external] = player_id
        if (
            players
            and conn.scalar(
                sa.select(m.suppression.c.subject_digest)
                .where(
                    m.suppression.c.subject_kind == "player",
                    m.suppression.c.subject_digest.in_(
                        [digest_subject(self.key, "player", value) for value in players]
                    ),
                )
                .limit(1)
            )
            is not None
        ):
            raise EnrichmentError("series_contains_suppressed_player")
        teams = dict(
            conn.execute(
                sa.select(Team.external_id, Team.id).where(
                    Team.provider == self.grant.provider, Team.data_origin == self.grant.origin
                )
            ).all()
        )
        allowed_champions = set(
            conn.scalars(
                sa.select(Champion.id).where(
                    Champion.id.in_(self.targets.values()),
                    Champion.provider == self.grant.provider,
                    Champion.data_origin == self.grant.origin,
                )
            )
        )
        return Bindings(
            series_id,
            external_id,
            stage_id,
            stage_external,
            games,
            series_teams,
            game_teams,
            game_players,
            players,
            teams,
            {key: value for key, value in self.targets.items() if value in allowed_champions},
        )

    def _reserve(
        self, external_id: str, group: str, refresh: bool, limits: tuple[int, int, int] = (10, 20, 3)
    ) -> Reservation | str:
        now = datetime.now(UTC)
        if external_id not in self.grant.series_ids or group not in self.grant.projection_hashes:
            raise EnrichmentError("subject_or_projection_not_authorized")
        endpoint = AUTHORIZED_PROJECTIONS[group].endpoint
        with self.engine.begin() as conn:
            scope = self._lock(conn)
            bindings = self._bindings(conn, external_id)
            job = (
                conn.execute(
                    sa.select(m.jobs).where(
                        m.jobs.c.series_id == bindings.series_id, m.jobs.c.group_name == group
                    )
                )
                .mappings()
                .one_or_none()
            )
            if job and job["lease_until"] and utc(job["lease_until"]) > now:
                return "in_progress"
            if (
                job
                and job["last_status"]
                in {"created", "corrected", "unchanged", "rolled_back", "diagnostics_only"}
                and not refresh
            ):
                return "checkpoint_complete"
            if scope["attempts"] >= self.grant.attempt_budget:
                return "budget_exhausted"
            ledger = h.requests if self.campaign_id else m.attempts
            recent = (
                sa.select(sa.func.count())
                .select_from(ledger)
                .where(ledger.c.endpoint == endpoint, ledger.c.attempted_at > now - timedelta(minutes=1))
            )
            if (conn.scalar(recent) or 0) >= (limits[0] if endpoint == "central" else limits[1]):
                return "rate_deferred"
            subject = digest_subject(self.key, "series", external_id)
            per_series = (
                ledger.c.subject_digest == subject
                if self.campaign_id
                else m.attempts.c.job_id.in_(
                    sa.select(m.jobs.c.id).where(m.jobs.c.series_id == bindings.series_id)
                )
            )
            if endpoint == "state" and (conn.scalar(recent.where(per_series)) or 0) >= limits[2]:
                return "rate_deferred"
            token = str(uuid4())
            lease = dict(
                lease=token, lease_until=now + timedelta(minutes=5), attempted_at=now, last_status="reserved"
            )
            job_id = job["id"] if job else str(uuid4())
            if job:
                conn.execute(m.jobs.update().where(m.jobs.c.id == job_id).values(**lease))
            else:
                conn.execute(
                    m.jobs.insert().values(id=job_id, series_id=bindings.series_id, group_name=group, **lease)
                )
            conn.execute(
                m.attempts.insert().values(
                    id=token, job_id=job_id, endpoint=endpoint, status="reserved", attempted_at=now
                )
            )
            if self.campaign_id:
                conn.execute(
                    h.requests.insert().values(
                        id=token,
                        campaign_id=self.campaign_id,
                        endpoint=endpoint,
                        group_name=group,
                        subject_digest=subject,
                        status="reserved",
                        attempted_at=now,
                    )
                )
            scope_table = self.scope_table
            conn.execute(
                scope_table.update()
                .where(scope_table.c.id == self.scope_id)
                .values(attempts=scope_table.c.attempts + 1)
            )
            return Reservation(job_id, token, bindings)

    def _finish(
        self,
        reservation: Reservation,
        status: str,
        batch: Batch | None = None,
        provider_version: str | None = None,
        query_version: str = QUERY_VERSION,
    ) -> str:
        with self.engine.begin() as conn:
            scope = self._lock(conn, administrative=True)
            job = (
                conn.execute(
                    sa.select(m.jobs).where(
                        m.jobs.c.id == reservation.job_id, m.jobs.c.lease == reservation.token
                    )
                )
                .mappings()
                .one_or_none()
            )
            if scope["status"] != "active" or job is None:
                return "discarded"
            if batch is not None:
                try:
                    self._approve(datetime.now(UTC))
                    if self._bindings(conn, reservation.bindings.external_id) != reservation.bindings:
                        raise EnrichmentError("canonical_bindings_changed")
                    with conn.begin_nested():
                        status = write_revision(conn, dict(job), batch, provider_version, query_version)
                        if self.campaign_id and status in {"created", "corrected"}:
                            revision_id = conn.scalar(
                                sa.select(m.revisions.c.id)
                                .join(
                                    m.jobs,
                                    sa.and_(
                                        m.jobs.c.id == m.revisions.c.job_id,
                                        m.jobs.c.revision_number == m.revisions.c.number,
                                    ),
                                )
                                .where(m.jobs.c.id == job["id"])
                            )
                            conn.execute(
                                h.sources.insert().values(
                                    revision_id=revision_id, campaign_id=self.campaign_id
                                )
                            )
                except EnrichmentError:
                    status = "discarded"
                except IntegrityError:
                    status = "referential_or_duplicate"
            conn.execute(
                m.jobs.update()
                .where(m.jobs.c.id == job["id"])
                .values(lease=None, lease_until=None, last_status=status)
            )
            conn.execute(
                m.attempts.update().where(m.attempts.c.id == reservation.token).values(status=status)
            )
            if self.campaign_id:
                conn.execute(
                    h.requests.update().where(h.requests.c.id == reservation.token).values(status=status)
                )
            if status in TERMINAL_ERRORS:
                scope_table = self.scope_table
                conn.execute(
                    scope_table.update().where(scope_table.c.id == self.scope_id).values(status="halted")
                )
            return status

    async def run_fixture(
        self, external_id: str, group: str, fetch: Fetcher, *, refresh: bool = False
    ) -> str:
        if self.grant.origin != "synthetic":
            raise EnrichmentError("synthetic_fixture_target_required")
        return await self._run(external_id, group, fetch, refresh)

    async def run_grid(
        self,
        external_id: str,
        group: str,
        settings: Settings,
        *,
        refresh: bool = False,
        telemetry: dict[str, int | str] | None = None,
        rate_ceiling: tuple[int, int, int] = (10, 20, 3),
        objectives_participation: bool = False,
        team_compatibility: bool = False,
        historical_bundle: str | None = None,
    ) -> str:
        if self.grant.origin != "real" or self.grant.provider != PROVIDER:
            raise EnrichmentError("real_grid_grant_required")
        self._approve(datetime.now(UTC))
        if (settings.grid_central_url, settings.grid_series_state_url) != (CENTRAL_URL, STATE_URL):
            raise EnrichmentError("open_access_endpoints_required")
        if objectives_participation and (not self.campaign_id or group != "objectives"):
            raise EnrichmentError("objectives_refinement_requires_canonical_scope")
        if team_compatibility and (
            not self.campaign_id
            or objectives_participation
            or group not in self.grant.team_compatibility_hashes
        ):
            raise EnrichmentError("team_compatibility_requires_exact_grant")
        if historical_bundle is not None and (
            not self.campaign_id
            or historical_bundle not in self.grant.historical_bundle_hashes
            or historical_bundle.removesuffix("_team") != group
            or objectives_participation
            or team_compatibility
        ):
            raise EnrichmentError("historical_bundle_requires_exact_grant")
        limits = settings.model_copy(
            update={
                "http_max_retries": 0,
                "grid_central_rpm": min(settings.grid_central_rpm, rate_ceiling[0], 15),
                "grid_series_global_rpm": min(settings.grid_series_global_rpm, rate_ceiling[1], 40),
                "grid_series_per_id_rpm": min(settings.grid_series_per_id_rpm, rate_ceiling[2], 3),
            }
        )
        async with GridClient(limits, attempt_limit=1) as client:

            async def fetch(projection: Projection, identity: str) -> Payload | CompatibleSelection:
                started = time.monotonic()
                try:
                    if historical_bundle is not None:
                        bundle = BUNDLES[historical_bundle]
                        try:
                            data = await client.series_state(identity, bundle.query)
                        except GridGraphQLError as exc:
                            if exc.data is None:
                                raise
                            return select_bundle(bundle, exc.data, exc)
                        return select_bundle(bundle, data)
                    if projection.endpoint == "central":
                        return await client.central(projection.query, {"seriesId": identity})
                    return await client.series_state(identity, projection.query)
                finally:
                    if telemetry is not None:
                        telemetry.update(
                            latency_ms=round((time.monotonic() - started) * 1000),
                            response_bytes=client.response_bytes,
                            http_attempts=client.attempts,
                        )

            rate_limits = (
                limits.grid_central_rpm,
                limits.grid_series_global_rpm,
                limits.grid_series_per_id_rpm,
            )
            projection = (
                TEAM_COMPATIBILITY[group]
                if team_compatibility
                else (OBJECTIVES_PARTICIPATION if objectives_participation else None)
            )
            return await self._run(
                external_id,
                group,
                fetch,
                refresh,
                telemetry,
                rate_limits,
                projection=projection,
                team_compatibility=team_compatibility
                or (historical_bundle is not None and historical_bundle.endswith("_team")),
            )

    async def _run(
        self,
        external_id: str,
        group: str,
        fetch: Fetcher,
        refresh: bool,
        telemetry: dict[str, int | str] | None = None,
        limits: tuple[int, int, int] = (10, 20, 3),
        *,
        projection: Projection | None = None,
        team_compatibility: bool = False,
    ) -> str:
        reservation = self._reserve(external_id, group, refresh, limits)
        if isinstance(reservation, str):
            return reservation
        query_version = (
            f"{QUERY_VERSION}-team-compatibility-v1"
            if team_compatibility
            else f"{QUERY_VERSION}-participant-v1"
            if projection
            else QUERY_VERSION
        )
        projection = projection or AUTHORIZED_PROJECTIONS[group]
        try:
            data = await fetch(projection, external_id)
            unavailable_aliases: tuple[str, ...] = ()
            selected = projection.fields
            if isinstance(data, CompatibleSelection):
                root, selected = data.root, data.fields
                actor_scope = "-team" if team_compatibility else ""
                query_version = f"{QUERY_VERSION}-historical-{data.variant}{actor_scope}-v1"
                unavailable_aliases = data.incomplete
                if telemetry is not None:
                    telemetry["historical_variant"] = data.variant
            else:
                root = required_object(
                    required_object(data).get("series" if projection.endpoint == "central" else "seriesState")
                )
            if group in DIAGNOSTIC_PROJECTIONS:
                results = analyze(group, root, reservation.bindings)
                if telemetry is not None:
                    telemetry.update(results)
                return self._finish(reservation, "diagnostics_only")
            provider_version = root.get("version")
            if not isinstance(provider_version, str) or not provider_version or len(provider_version) > 255:
                provider_version = None
            started = time.monotonic()
            fields = frozenset(re.findall(r"[_A-Za-z][_0-9A-Za-z]*", selected))
            batch = adapt(
                root,
                group,
                reservation.bindings,
                fields,
                allow_inactive_unbound=bool(self.campaign_id)
                and group in ("performance", "objectives")
                and "participationStatus" in fields,
                team_only=team_compatibility,
            )
            for alias in unavailable_aliases:
                batch.coverage[f"series.selection.{alias}", "unavailable"] += 1
            if telemetry is not None:
                telemetry.update(
                    transform_ms=round((time.monotonic() - started) * 1000),
                    normalized_rows=sum(len(rows) for rows in batch.rows.values()),
                    unbound_inactive_excluded=batch.coverage["game.player.id", "inactive_unbound"],
                )
        except EnrichmentInputError as exc:
            if telemetry is not None:
                # Adapter exceptions are fixed diagnostic enums, without source identifiers.
                telemetry["diagnostic"] = str(exc)
            return self._finish(reservation, "invalid_selection")
        except GridGraphQLError as exc:
            codes = {
                str(ext.get("code", "")).upper()
                for item in exc.errors
                if isinstance(ext := item.get("extensions"), dict)
            }
            messages = [str(item.get("message", "")).lower() for item in exc.errors]
            denied = (
                "forbidden",
                "unauthorized",
                "not authorized",
                "permission denied",
                "access denied",
                "not entitled",
            )
            limited = ("rate limit", "too many requests", "quota exceeded")
            if codes & {
                "FORBIDDEN",
                "UNAUTHENTICATED",
                "UNAUTHORIZED",
                "ACCESS_DENIED",
                "PERMISSION_DENIED",
            } or any(marker in message for message in messages for marker in denied):
                return self._finish(reservation, "access_denied")
            if codes & {"RATE_LIMITED", "TOO_MANY_REQUESTS"} or any(
                marker in message for message in messages for marker in limited
            ):
                return self._finish(reservation, "rate_limited")
            if telemetry is not None:
                telemetry["diagnostic"] = (
                    "graphql_validation" if "GRAPHQL_VALIDATION_FAILED" in codes else "graphql_execution"
                )
            return self._finish(reservation, "graphql_error")
        except httpx.HTTPStatusError as exc:
            status = {401: "access_denied", 403: "access_denied", 429: "rate_limited"}.get(
                exc.response.status_code, "http_error"
            )
            return self._finish(reservation, status)
        except (httpx.RequestError, GridClientError) as exc:
            if telemetry is not None:
                telemetry["diagnostic"] = type(exc).__name__
            return self._finish(reservation, "transport_or_protocol_error")
        return self._finish(reservation, "observed", batch, provider_version, query_version)

    def rollback(self, external_id: str, group: str, revision: int) -> None:
        with self.engine.begin() as conn:
            self._lock(conn)
            bound = self._bindings(conn, external_id)
            job_id = conn.scalar(
                sa.select(m.jobs.c.id).where(
                    m.jobs.c.series_id == bound.series_id,
                    m.jobs.c.group_name == group,
                    m.jobs.c.lease.is_(None),
                )
            )
            if (
                not job_id
                or conn.scalar(
                    sa.select(m.revisions.c.id).where(
                        m.revisions.c.job_id == job_id, m.revisions.c.number == revision
                    )
                )
                is None
            ):
                raise EnrichmentError("rollback_revision_unavailable")
            conn.execute(
                m.jobs.update()
                .where(m.jobs.c.id == job_id)
                .values(revision_number=revision, last_status="rolled_back")
            )

    def suppress_player(self, external_id: str) -> None:
        with self.engine.begin() as conn:
            self._lock(conn, administrative=True)
            player_id = sa.select(Player.id).where(
                Player.provider == self.grant.provider,
                Player.data_origin == self.grant.origin,
                Player.external_id == external_id,
            )
            series = sa.select(Game.series_id).join(GamePlayer).where(GamePlayer.player_id.in_(player_id))
            blocked_ids = conn.scalars(sa.select(Series.external_id).where(Series.id.in_(series))).all()
            subjects = [("player", external_id), *(("series", series_id) for series_id in blocked_ids)]
            for kind, subject in subjects:
                marker = digest_subject(self.key, kind, subject)
                if (
                    conn.scalar(
                        sa.select(m.suppression.c.subject_digest).where(
                            m.suppression.c.subject_kind == kind,
                            m.suppression.c.subject_digest == marker,
                        )
                    )
                    is None
                ):
                    conn.execute(
                        m.suppression.insert().values(
                            subject_kind=kind, subject_digest=marker, suppressed_at=datetime.now(UTC)
                        )
                    )
            conn.execute(m.jobs.delete().where(m.jobs.c.series_id.in_(series)))
            if self.campaign_id:
                # The canonical reader serves the base roster as well as enriched facts.
                conn.execute(sa.delete(GamePlayer).where(GamePlayer.player_id.in_(player_id)))
                conn.execute(sa.delete(Player).where(Player.id.in_(player_id)))
                marker = hmac.digest(self.key, external_id.encode(), "sha256").hex()
                if (
                    conn.scalar(
                        sa.select(CatalogSuppression.player_digest).where(
                            CatalogSuppression.player_digest == marker
                        )
                    )
                    is None
                ):
                    conn.execute(sa.insert(CatalogSuppression).values(player_digest=marker))

    def revoke(self) -> None:
        with self.engine.begin() as conn:
            self._lock(conn, administrative=True)
            if self.campaign_id:
                conn.execute(
                    h.campaign.update().where(h.campaign.c.id == self.campaign_id).values(status="closed")
                )
                return
            conn.execute(m.jobs.delete())
            conn.execute(m.scope.update().values(status="revoked"))


def write_revision(
    conn: Connection,
    job: Mapping[str, Any],
    batch: Batch,
    provider_version: str | None,
    query_version: str = QUERY_VERSION,
) -> str:
    digest = content_digest(
        {
            "facts": {target.name: sorted(rows, key=content_digest) for target, rows in batch.rows.items()},
            "coverage": sorted(
                (key, status, count) for (key, status), count in batch.coverage.items() if count
            ),
            "provider_version": provider_version,
            "query_version": query_version,
        }
    )
    versions = sa.select(m.revisions.c.number, m.revisions.c.content_hash).where(
        m.revisions.c.job_id == job["id"]
    )
    current = conn.execute(versions.where(m.revisions.c.number == job["revision_number"])).one_or_none()
    if current and current.content_hash == digest:
        return "unchanged"
    number = (
        conn.scalar(sa.select(sa.func.max(m.revisions.c.number)).where(m.revisions.c.job_id == job["id"]))
        or 0
    ) + 1
    revision = str(uuid4())
    conn.execute(
        m.revisions.insert().values(
            id=revision,
            job_id=job["id"],
            number=number,
            content_hash=digest,
            query_version=query_version,
            provider_version=provider_version,
            observed_at=datetime.now(UTC),
        )
    )
    for target in m.Base.metadata.sorted_tables:
        if rows := batch.rows.get(target):
            conn.execute(target.insert(), [row | {"revision_id": revision} for row in rows])
    coverage = [
        {"revision_id": revision, "path": key, "status": status, "row_count": count}
        for (key, status), count in batch.coverage.items()
        if count
    ]
    if coverage:
        conn.execute(m.field_coverage.insert(), coverage)
    conn.execute(m.jobs.update().where(m.jobs.c.id == job["id"]).values(revision_number=number))
    return "corrected" if current else "created"
