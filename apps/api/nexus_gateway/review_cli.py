"""Local operator commands for the dedicated review gateway."""

import argparse
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

import uvicorn

from nexus_gateway.app import create_app
from nexus_gateway.config import GatewayConfig, default_home, load_config
from nexus_gateway.review import ReviewStore


def configuration(owner_home: Path, origin: str) -> GatewayConfig:
    if not re.fullmatch(r"https://(?:[a-z0-9][a-z0-9-]*\.)+[a-z]{2,63}", origin):
        raise ValueError("A dedicated HTTPS hostname is required.")
    owner = load_config(owner_home)
    if origin == owner.origin or owner.port == 3382:
        raise ValueError("Review and owner endpoints must be separate.")
    return GatewayConfig(owner_home / "judges", origin, owner.web_upstream, owner.api_upstream, port=3382)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("configure")
    serve = actions.add_parser("serve")
    serve.add_argument("--draft-only", action="store_true", help="Disable Explorer and catalog GET routes.")
    actions.add_parser("status")
    actions.add_parser("issue").add_argument("--until", required=True, help="UTC YYYY-MM-DDTHH:MMZ")
    actions.add_parser("revoke").add_argument("id")
    args = parser.parse_args(argv)
    home = default_home()
    path = home / "judges" / "origin.txt"
    if args.action == "configure":
        config = configuration(home, input("Dedicated HTTPS origin: ").strip().lower())
        config.home.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as file:
            file.write(config.origin)
        print("Review origin saved. No tunnel or invitation created.")
        return 0
    config = configuration(home, path.read_text(encoding="utf-8").strip())
    store = ReviewStore(config.home, config.origin)
    if args.action == "serve":
        uvicorn.run(
            create_app(config, review=store, draft_only=args.draft_only),
            host="127.0.0.1",
            port=config.port,
            access_log=False,
            proxy_headers=False,
            log_level="warning",
        )
    elif args.action == "issue":
        if not sys.stdout.isatty():
            raise ValueError("Issue codes in an interactive console only.")
        expires = datetime.strptime(args.until, "%Y-%m-%dT%H:%MZ").replace(tzinfo=UTC)
        label, code = store.issue(expires.timestamp())
        print(f"Review ID {label} · valid until {args.until}\n{config.origin}/auth/login\n{code}")
    elif args.action == "revoke":
        if not store.revoke(args.id):
            raise ValueError("Unknown ID.")
        print("Access and associated sessions revoked.")
    else:
        rows = store.active()
        print(f"Active review passes: {len(rows)}")
        for label, expiry in rows:
            print(label, datetime.fromtimestamp(expiry, UTC).isoformat())
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, EOFError):
        sys.exit("Review command failed. Check configuration, ID, terminal and expiry.")
