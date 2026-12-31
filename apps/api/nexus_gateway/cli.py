"""Local owner administration for remote access. Run only on the Nexus computer.

Invitation links are secrets. The command shows them only in an interactive console and never
writes them to files or logs.
"""

import argparse
import getpass
import secrets
import sys
from datetime import UTC, datetime

from nexus_gateway.config import ConfigError, GatewayConfig, load_config
from nexus_gateway.store import AuthStore, StoreError


def _when(value: float | None) -> str:
    if value is None:
        return "-"
    return datetime.fromtimestamp(value, UTC).strftime("%Y-%m-%d %H:%M UTC")


def invite(config: GatewayConfig, store: AuthStore, label: str, qr: bool) -> int:
    if not sys.stdout.isatty():
        print("Refusing to print an invitation outside an interactive console.", file=sys.stderr)
        return 2
    token = store.create_invite(label, config.invite_seconds)
    url = f"{config.origin}/auth/enroll#{token}"
    minutes = config.invite_seconds // 60
    print(
        f"One-time invitation for '{label}'. It expires in {minutes} minutes and replaces older invitations."
    )
    print("Open it only on your own device. Do not share, paste or photograph it.\n")
    if qr:
        import segno

        segno.make(url, error="m").terminal(compact=True)
    print(url)
    print("\nClose this window after registering the device.")
    return 0


def credentials(store: AuthStore) -> int:
    rows = store.credentials()
    if not rows:
        print("No passkeys are registered.")
        return 0
    print(f"{'ID':<18} {'Label':<20} {'Type':<12} {'Registered':<20} {'Last used':<20} State")
    for c in rows:
        state = "revoked " + _when(c.revoked_at) if c.revoked_at else "active"
        kind = "synced" if c.backed_up else c.device_type
        print(
            f"{c.credential_id.hex()[:16]:<18} {c.label[:20]:<20} {kind:<12} {_when(c.created_at):<20}"
            f" {_when(c.last_used_at):<20} {state}"
        )
    return 0


def set_pin(store: AuthStore, config: GatewayConfig, from_stdin: bool) -> int:
    if from_stdin:
        pin = sys.stdin.readline(14)
        if pin.endswith("\n"):
            pin = pin[:-1]
            if pin.endswith("\r"):
                pin = pin[:-1]
    else:
        pin = getpass.getpass("New demo PIN (4–12 digits): ")
        confirmation = getpass.getpass("Confirm demo PIN: ")
        if not secrets.compare_digest(pin, confirmation):
            raise StoreError("pin_mismatch")
    store.set_pin(pin, config.rp_id)
    print("PIN login enabled. Existing PIN sessions were revoked.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="nexus-remote", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    create = commands.add_parser("invite", help="Create a one-time device registration link.")
    create.add_argument("--label", default="Personal device")
    create.add_argument("--no-qr", action="store_true")
    commands.add_parser("credentials", help="List registered passkeys.")
    pin = commands.add_parser("set-pin", help="Set or replace the local demo PIN.")
    pin.add_argument("--stdin", action="store_true", help=argparse.SUPPRESS)
    commands.add_parser("disable-pin", help="Disable PIN login and revoke its sessions.")
    revoke = commands.add_parser("revoke-credential", help="Revoke one passkey and its sessions.")
    revoke.add_argument("credential_id", help="The first 8 or more hexadecimal characters of the ID.")
    commands.add_parser("revoke-sessions", help="Sign out every remote session.")
    commands.add_parser("revoke-invites", help="Cancel every unused invitation.")
    commands.add_parser("status", help="Show counts without secrets.")
    args = parser.parse_args(argv)
    try:
        config = load_config()
    except ConfigError as error:
        print(error, file=sys.stderr)
        return 2
    store = AuthStore(config.database)
    try:
        if args.command == "invite":
            return invite(config, store, args.label, not args.no_qr)
        if args.command == "credentials":
            return credentials(store)
        if args.command == "set-pin":
            return set_pin(store, config, args.stdin)
        if args.command == "disable-pin":
            if store.disable_pin():
                print("PIN login disabled and its sessions revoked.")
            else:
                print("PIN login was already disabled.")
            return 0
        if args.command == "revoke-credential":
            count = store.revoke_credential(args.credential_id)
            print(f"Revoked {count} passkey(s) and their sessions.")
            return 0 if count else 1
        if args.command == "revoke-sessions":
            print(f"Revoked {store.revoke_sessions()} session(s).")
            return 0
        if args.command == "revoke-invites":
            print(f"Cancelled {store.revoke_invites()} invitation(s).")
            return 0
        active = len(store.credentials(include_revoked=False))
        print(f"origin={config.origin}")
        print(f"active_passkeys={active}")
        print(f"active_sessions={store.active_sessions(config.session_idle_seconds)}")
        print(f"pin_login={store.pin_state()}")
        return 0
    except StoreError as error:
        print(f"Rejected: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
