"""Private B12 scoring. Candidate indices only, never provider identifiers."""

import json
from importlib.util import find_spec
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

WIDTH = 26
Number = Annotated[float, Field(strict=True, ge=-10000, le=10000, allow_inf_nan=False)]
Feature = Annotated[float, Field(strict=True, ge=0, le=100, allow_inf_nan=False)]
Vector = Annotated[list[Feature], Field(min_length=WIDTH, max_length=WIDTH)]
Coefficients = Annotated[list[Number], Field(min_length=WIDTH, max_length=WIDTH)]
Band = Annotated[int, Field(strict=True, ge=-1, le=3)]
HAS_SCORER = find_spec("numpy") is not None and find_spec("scipy") is not None


class BanInput(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    phase: int = Field(ge=1, le=2)
    rows: list[Vector] = Field(min_length=1, max_length=256)
    costs: list[Band] = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def aligned(self) -> "BanInput":
        if len(self.costs) != len(self.rows):
            raise ValueError("Invalid cost alignment")
        return self


class Regression(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mean: Coefficients
    scale: Coefficients
    weights: Coefficients
    intercept: Number

    @model_validator(mode="after")
    def valid_scale(self) -> "Regression":
        if min(self.scale) < 0.05:
            raise ValueError("Invalid scale")
        return self


class BanPhase(BaseModel):
    model_config = ConfigDict(extra="forbid")
    rival: Regression
    conditional: Regression
    tie: Regression

    def rank(self, body: BanInput) -> list[int]:
        import numpy as np
        from scipy.special import expit

        # Preserve the vectorized fit arithmetic, including exact B9 tie order.
        x = np.log1p(100 * np.asarray(body.rows, dtype=np.float32).astype(float))

        def score(m: Regression) -> np.ndarray:
            return (x - np.asarray(m.mean)) / np.asarray(m.scale) @ np.asarray(m.weights) + m.intercept

        r = expit(score(self.rival))
        o = (1 - r) * expit(score(self.conditional))
        bans = score(self.tie)
        ids = np.flatnonzero(np.asarray(body.costs) != 3)
        order = ids[np.lexsort((ids, -bans[ids], -r[ids]))]
        no_own = neither = 1.0
        for pos in range(min(3, len(order))):
            if pos:
                rest = order[pos:]
                gain = neither * r[rest] - (no_own - neither) * o[rest]
                rest[:] = rest[np.lexsort((rest, -bans[rest], -gain))]
            i = order[pos]
            no_own *= 1 - o[i]
            neither *= max(0, 1 - o[i] - r[i])
        return [int(i) for i in order[:3]]


class BanModel(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal["DI-03A-B12"]
    origin: Literal["real"]
    authorization: Literal["DI-03A docs/data-license.md"]
    catalog: tuple[int, int, int]
    phases: tuple[BanPhase, BanPhase]

    def rank(self, body: BanInput) -> list[int]:
        return self.phases[body.phase - 1].rank(body)


def load_bans(path: Path, catalog: Path) -> BanModel | None:
    if not HAS_SCORER:
        return None
    try:
        model = BanModel.model_validate(json.loads(path.read_bytes()))
        wal = Path(str(catalog) + "-wal")
        if wal.exists() and wal.stat().st_size:
            return None
        stat = catalog.stat()
        if model.catalog == (stat.st_ino, stat.st_size, stat.st_mtime_ns):
            return model
    except (OSError, ValidationError, ValueError):
        pass
    return None
