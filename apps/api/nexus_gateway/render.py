"""Single-container judge service. No snapshot means no reviewer sessions."""

import asyncio
import json
import os
import re
import socket
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
import uvicorn

from nexus_gateway.app import create_app
from nexus_gateway.config import GatewayConfig
from nexus_gateway.release import SECRETS, materialize
from nexus_gateway.review import ReviewStore


def configure_passes(store: ReviewStore, raw: str) -> None:
    entries = json.loads(raw)
    if not isinstance(entries, dict) or not entries:
        raise ValueError("Missing review grants")
    now = time.time()
    with store.connect() as db:
        for digest, expiry in entries.items():
            if not re.fullmatch("[a-f0-9]{64}", digest) or type(expiry) is not int:
                raise ValueError("Invalid review grant")
            if expiry > now + 60 * 86400:
                raise ValueError("Review window too long")
            if expiry > now:
                db.execute(
                    "INSERT INTO passes VALUES (?, ?, ?, ?)",
                    (digest[:16], store.origin, bytes.fromhex(digest), expiry),
                )


def provision(home: Path, store: ReviewStore) -> bool:
    url = os.environ.pop("REVIEW_SNAPSHOT_URL", "")
    expected = os.environ.pop("REVIEW_SHA256", "")
    grants = os.environ.pop("REVIEW_PASSES", "")
    public = (SECRETS / "aracne-runtime.json").is_file()
    if public:
        if url or grants or expected:
            raise ValueError("Ambiguous runtime mode")
        expected = materialize(home / "runtime.zip")
    elif not any((url, expected, grants)):
        return False
    if not re.fullmatch("[a-f0-9]{64}", expected):
        raise ValueError("Missing digest")
    from nexus_gateway.snapshot import restore

    bundle = home / "runtime.zip" if public else Path("/run/private/runtime.zip")
    if url:
        if not url.startswith("https://"):
            raise ValueError("HTTPS required")
        bundle = home / "runtime.zip"
        with httpx.stream("GET", url, timeout=90, trust_env=False) as response:
            response.raise_for_status()
            with bundle.open("xb") as stream:
                for chunk in response.iter_bytes(1024 * 1024):
                    stream.write(chunk)
    os.environ["NEXUS_MODEL_HOME"] = str(home / "models")
    restore(bundle, expected, home / "models")
    if url or public:
        bundle.unlink()
    if not public:
        configure_passes(store, grants)
    return public


def main() -> None:
    os.umask(0o077)
    with TemporaryDirectory() as temp:
        home = Path(temp)
        os.environ["LOCALAPPDATA"] = temp
        config = GatewayConfig(home, os.environ["RENDER_EXTERNAL_URL"])
        review = ReviewStore(home, config.origin)
        try:
            public = provision(home, review)
            os.environ["ARACNE_PUBLIC_SUMMARIES"] = "1" if public else "0"
        except Exception:
            raise SystemExit("Private provisioning failed. Check source, digest and grants.") from None
        commands = [
            ["node", "node_modules/next/dist/bin/next", "start", "-H", "127.0.0.1", "-p", "3371"],
            [
                sys.executable,
                "-m",
                "uvicorn",
                "nexus_api.main:app",
                "--port",
                "8871",
                "--no-access-log",
                "--no-proxy-headers",
            ],
        ]
        processes: list[subprocess.Popen[bytes]] = []
        try:
            for cmd in commands:
                processes.append(subprocess.Popen(cmd, cwd="/srv/web" if cmd[0] == "node" else "/srv"))
            for port in (3371, 8871):
                for _ in range(300):
                    if any(p.poll() is not None for p in processes):
                        raise SystemExit("Upstream exited")
                    try:
                        with socket.create_connection(("127.0.0.1", port), timeout=1):
                            break
                    except OSError:
                        time.sleep(0.2)
                else:
                    raise SystemExit("Upstream timed out")
            app = create_app(config, review=review, draft_only=True, public_summary=public)
            server = uvicorn.Server(
                uvicorn.Config(
                    app,
                    host="0.0.0.0",
                    port=int(os.getenv("PORT", "10000")),
                    access_log=False,
                    proxy_headers=False,
                )
            )

            async def monitor() -> None:
                task = asyncio.create_task(server.serve())
                while not task.done():
                    if any(p.poll() is not None for p in processes):
                        server.should_exit = True
                    await asyncio.sleep(0.5)
                await task
                if any(p.poll() is not None for p in processes):
                    raise SystemExit("Upstream exited")

            asyncio.run(monitor())
        finally:
            for process in processes:
                process.terminate()
                process.wait(timeout=10)


if __name__ == "__main__":
    main()
