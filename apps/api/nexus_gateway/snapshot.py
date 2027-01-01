"""Offline export and verified startup for an authorized read-only review snapshot."""

import hashlib
import json
import shutil
import sys
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from nexus_data_core.storage.catalog import SCOPE, catalog_home
from nexus_data_core.storage.enrichment_pilot import CANONICAL_DATABASE, verify_pilot_source

MODELS = (
    "urgency-study/active-v1.json",
    "split-study/active-cost-v1.json",
    "fearless-study/2026-rules/active-cost-v1.json",
    "fearless-study/2026-rules/active-risk-v1.json",
    "fearless-study/2026-rules/active-hybrid-v1.json",
    "split-study/leader/active-v1.json",
    "split-study/hybrid/active-risk-v1.json",
    "ban-study/clean/active-v1.json",
)
GATE = ("catalog.sqlite", "state.json", "approval.json")


def identity(path: Path) -> list[int]:
    stat = path.stat()
    if path.is_symlink() or not path.is_file() or stat.st_nlink != 1:
        raise ValueError("Invalid snapshot file")
    for suffix in ("-wal", "-journal"):
        sidecar = Path(str(path) + suffix)
        if sidecar.exists() and sidecar.stat().st_size:
            raise ValueError("Use a quiescent snapshot")
    return [stat.st_ino, stat.st_size, stat.st_mtime_ns]


def checksum(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def export(destination: Path, models: Path) -> None:
    verify_pilot_source()
    source = identity(CANONICAL_DATABASE)
    gate = catalog_home() / SCOPE
    files = {name: gate / name for name in GATE}
    files["history.sqlite"] = CANONICAL_DATABASE
    before = {name: identity(path) for name, path in files.items()}
    with ZipFile(destination, "x", ZIP_DEFLATED, compresslevel=1) as archive:
        for name in MODELS:
            data = (models / name).read_bytes()
            if json.loads(data)["catalog"] != source:
                raise ValueError("Stale model")
            archive.writestr(name, data)
        for name, path in files.items():
            archive.write(path, name)
        verify_pilot_source()
        if before != {name: identity(path) for name, path in files.items()}:
            raise ValueError("Snapshot changed during export")
        archive.writestr("source.json", json.dumps(source))


def restore(bundle: Path, expected: str, models: Path) -> None:
    if checksum(bundle) != expected:
        raise ValueError("Unexpected snapshot digest")
    gate = catalog_home() / SCOPE
    targets = {name: gate / name for name in GATE}
    targets["history.sqlite"] = CANONICAL_DATABASE
    with ZipFile(bundle) as archive:
        names = [*targets, *MODELS, "source.json"]
        if sorted(archive.namelist()) != sorted(names):
            raise ValueError("Unexpected snapshot members")
        source = json.loads(archive.read("source.json"))
        for name, target in targets.items():
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(name) as stream, target.open("xb") as output:
                shutil.copyfileobj(stream, output, 1024 * 1024)
            target.chmod(0o400)
        local = identity(CANONICAL_DATABASE)
        if source[1] != local[1]:
            raise ValueError("Snapshot size mismatch")
        verify_pilot_source()
        for name in MODELS:
            model = json.loads(archive.read(name))
            if model["catalog"] != source:
                raise ValueError("Snapshot mismatch")
            model["catalog"] = local
            path = models / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("x", encoding="utf-8") as output:
                json.dump(model, output)
            path.chmod(0o400)


if __name__ == "__main__":
    target = Path(sys.argv[1]).resolve()
    if target.is_relative_to(Path.cwd().resolve()):
        raise SystemExit("Choose a private destination outside the checkout")
    export(target, Path(sys.argv[2]))
    print(checksum(target))
