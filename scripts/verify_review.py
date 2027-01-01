"""Rehearse the judge gateway over ephemeral loopback TLS. No live invitations or DNS."""

import argparse
import asyncio
import base64
import hashlib
import json
import shutil
import socket
import subprocess
import tempfile
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

import uvicorn
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from nexus_gateway.app import create_app
from nexus_gateway.config import GatewayConfig
from nexus_gateway.review import LIFETIME, ReviewStore


def certificate(home: Path, lifetime: int) -> str:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "review.test")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(seconds=lifetime, minutes=5))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName("review.test")]), critical=False)
        .sign(key, hashes.SHA256())
    )
    (home / "tls.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (home / "key.pem").write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    public = key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return base64.b64encode(hashlib.sha256(public).digest()).decode()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--present", action="store_true", help="Hand over the live report on this host.")
    mode.add_argument("--ready", action="store_true", help="Check the handoff without showing a window.")
    parser.add_argument("--draft-only", action="store_true", help="Rehearse without Explorer access.")
    args = parser.parse_args()
    flags = ["--present"] if args.present else ["--ready"] if args.ready else []
    node = shutil.which("node")
    if not node:
        raise RuntimeError("Node is required.")
    with tempfile.TemporaryDirectory() as temp, socket.socket() as sock:
        home = Path(temp)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        config = GatewayConfig(home, "https://review.test", port=port)
        review = ReviewStore(home, config.origin)
        lifetime = LIFETIME if args.present else 600
        label, code = review.issue(time.time() + lifetime)
        pin = certificate(home, lifetime)
        server = uvicorn.Server(
            uvicorn.Config(
                create_app(config, review=review, draft_only=args.draft_only),
                host="127.0.0.1",
                port=port,
                ssl_keyfile=str(home / "key.pem"),
                ssl_certfile=str(home / "tls.pem"),
                access_log=False,
                log_level="warning",
                proxy_headers=False,
                timeout_graceful_shutdown=5,
            )
        )

        def serve() -> None:
            # Keep TLS shutdown of cancelled browser prefetches off the Windows proactor.
            with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
                runner.run(server.serve(sockets=[sock]))

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.1)
            if not server.started:
                raise RuntimeError("Local HTTPS rehearsal did not start.")
            return subprocess.run(
                [node, "scripts/gameplanner.mjs", "--review", *flags],
                cwd=Path(__file__).resolve().parents[1] / "apps/web",
                input=json.dumps({"code": code, "port": port, "pin": pin}),
                text=True,
                timeout=None if args.present else 540,
                check=False,
            ).returncode
        finally:
            review.revoke(label)
            server.should_exit = True
            thread.join(15)


if __name__ == "__main__":
    raise SystemExit(main())
