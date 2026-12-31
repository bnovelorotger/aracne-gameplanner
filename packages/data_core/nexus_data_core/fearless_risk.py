"""Private F4, F6, S2 and S3 inference on ordered, identifier-free decision inputs."""

from math import exp, log1p
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

Value = Annotated[float, Field(strict=True, ge=0, le=100, allow_inf_nan=False)]
Vector = Annotated[list[Value], Field(min_length=17, max_length=17)]
Slope = Annotated[float, Field(strict=True, ge=-10000, le=10000, allow_inf_nan=False)]
Coefficients = Annotated[list[Slope], Field(min_length=35, max_length=35)]


class RiskInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    pick: bool
    ban: bool
    rows: list[Vector] = Field(min_length=1, max_length=200)

    @model_validator(mode="after")
    def opportunities(self) -> "RiskInput":
        if not (self.pick or self.ban):
            raise ValueError("No rival action")
        return self


class Artifact(BaseModel):
    model_config = ConfigDict(extra="forbid")
    origin: Literal["real"]
    authorization: Literal["DI-03C docs/data-license.md"]
    catalog: tuple[int, int, int]


class Specialists(Artifact):
    pick: Coefficients
    ban: Coefficients

    def score(self, row: list[float], pick: bool, ban: bool) -> float:
        x = [log1p(100 * v) for v in row] + [float(v > 0) for v in row]

        def component(beta: list[float]) -> float:
            logit = beta[0] + sum(w * t for w, t in zip(beta[1:], x, strict=True))
            return 1 / (1 + exp(-max(-700, logit)))

        return (component(self.pick) if pick else 0) + (component(self.ban) if ban else 0)

    def order(self, body: RiskInput) -> list[int]:
        return sorted(range(len(body.rows)), key=lambda i: -self.score(body.rows[i], body.pick, body.ban))


class RiskModel(Specialists):
    protocol: Literal["DI-03C-F4-sum"]


Extra = Annotated[list[Value], Field(min_length=26, max_length=26)]


class FearlessInput(RiskInput):
    game: int | None = Field(default=None, ge=1, le=5)
    extra: list[Extra] | None = Field(default=None, min_length=1, max_length=200)

    @model_validator(mode="after")
    def context(self) -> "FearlessInput":
        if self.extra is not None and (self.game is None or len(self.extra) != len(self.rows)):
            raise ValueError("Missing game or unaligned leader inputs")
        if self.game == 1 and any(any(row[-3:]) for row in self.rows):
            raise ValueError("Opening game cannot use prior games")
        return self


class StandardInput(RiskInput):
    extra: list[Extra] | None = Field(default=None, min_length=1, max_length=200)

    @model_validator(mode="after")
    def no_series_history(self) -> "StandardInput":
        if self.extra is not None and len(self.extra) != len(self.rows):
            raise ValueError("Unaligned leader features")
        if any(any(row[-3:]) for row in self.rows):
            raise ValueError("Standard boards do not use prior games")
        return self


class StandardHybrid(Specialists):
    protocol: Literal["DI-03C-S2-hybrid"]

    def order(self, body: RiskInput) -> list[int]:
        # Rows arrive in current standard order. Preserve the first and the relative tail.
        if len(body.rows) < 3:
            return list(range(len(body.rows)))
        choices = [i for i in super().order(body) if i != 0][:2]
        return [0, *choices, *(i for i in range(1, len(body.rows)) if i not in choices)]


def _probability(beta: list[float], raw: list[float], *, flags: bool) -> float:
    x = [log1p(100 * v) for v in raw]
    if flags:
        x.extend(float(v > 0) for v in raw)
    logit = beta[0] + sum(w * t for w, t in zip(beta[1:], x, strict=True))
    return 1 / (1 + exp(-max(-700, logit)))


class StandardLeaders(Artifact):
    protocol: Literal["DI-03C-S3"]
    ban: list[Slope] = Field(min_length=87, max_length=87)
    pick: list[Slope] = Field(min_length=87, max_length=87)
    mixed: list[Slope] = Field(min_length=21, max_length=21)

    def probability(
        self, row: list[float], extra: list[float], mode: Literal["ban", "pick", "mixed"]
    ) -> float:
        if mode == "mixed":
            # Four original signals plus the phase and target columns of S3.
            raw = row[:4] + [extra[i] for i in (2, 3, 4, 13, 14, 19, 20, 25, 6, 7, 8, 9, 21, 22, 23, 24)]
            return _probability(self.mixed, raw, flags=False)
        return _probability(self.pick if mode == "pick" else self.ban, row + extra, flags=True)

    def rank(self, body: StandardInput, hybrid: StandardHybrid) -> tuple[str, list[int]]:
        if body.extra is None or hybrid.catalog != self.catalog:
            raise ValueError("Missing or incompatible S3 context")
        mode: Literal["ban", "pick", "mixed"] = (
            "mixed" if body.pick and body.ban else "pick" if body.pick else "ban"
        )
        scores = [self.probability(r, e, mode) for r, e in zip(body.rows, body.extra, strict=True)]
        first = scores.index(max(scores))
        follow = [i for i in Specialists.order(hybrid, body) if i != first][:2]
        return mode, [first, *follow, *(i for i in range(len(scores)) if i != first and i not in follow)]


class FearlessHybrid(Artifact):
    protocol: Literal["DI-03C-F6"]
    decision: Literal["owner-ranking-only-brier-exception"]
    pick: list[Slope] = Field(min_length=87, max_length=87)

    def rank(
        self, body: FearlessInput, base: RiskModel, standard: StandardLeaders
    ) -> tuple[str | None, list[int]]:
        if not self.catalog == base.catalog == standard.catalog:
            raise ValueError("Incompatible catalog")
        order = base.order(body)
        if body.extra is None or body.game is None or (body.game > 1 and body.ban):
            return None, order
        pairs = zip(body.rows, body.extra, strict=True)
        if body.game == 1:
            mode: Literal["ban", "pick", "mixed"] = (
                "mixed" if body.pick and body.ban else "pick" if body.pick else "ban"
            )
            scores = [standard.probability(r, e, mode) for r, e in pairs]
            leader = "opener"
        else:
            scores = [_probability(self.pick, r + e, flags=True) for r, e in pairs]
            leader = "refit"
        first = scores.index(max(scores))
        return leader, [first, *(i for i in order if i != first)]


def load_artifact[T: Artifact](path: Path, catalog: Path, schema: type[T]) -> T | None:
    try:
        model = schema.model_validate_json(path.read_bytes())
        wal = Path(str(catalog) + "-wal")
        if wal.exists() and wal.stat().st_size:
            return None
        stat = catalog.stat()
        if model.catalog == (stat.st_ino, stat.st_size, stat.st_mtime_ns):
            return model
    except (OSError, ValidationError):
        pass
    return None


def active(path: Path, catalog: Path, schema: type[Specialists] = RiskModel) -> Specialists | None:
    return load_artifact(path, catalog, schema)
