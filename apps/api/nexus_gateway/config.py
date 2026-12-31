"""Local gateway configuration. Personal hostnames stay in the local remote home, never in Git."""

import json
import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

HOME_ENV = "NEXUS_REMOTE_HOME"
CONFIG_FILE = "remote.json"
LOOPBACK_HOSTS = ("127.0.0.1", "::1", "localhost")


class ConfigError(ValueError):
    pass


def default_home() -> Path:
    configured = os.environ.get(HOME_ENV)
    if configured:
        return Path(configured)
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        raise ConfigError(f"Set {HOME_ENV} to the local remote-access directory.")
    return Path(local) / "NexusIntelligence" / "remote"


def _loopback_url(value: str, name: str) -> str:
    parts = urlsplit(value)
    if parts.scheme != "http" or parts.hostname not in LOOPBACK_HOSTS or not parts.port:
        raise ConfigError(f"{name} must be an http loopback URL with an explicit port.")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise ConfigError(f"{name} must not contain a path.")
    return f"http://{parts.hostname}:{parts.port}"


@dataclass(frozen=True)
class GatewayConfig:
    home: Path
    origin: str
    web_upstream: str = "http://127.0.0.1:3371"
    api_upstream: str = "http://127.0.0.1:8871"
    port: int = 3381
    session_idle_seconds: int = 12 * 3600
    session_absolute_seconds: int = 7 * 24 * 3600
    invite_seconds: int = 600
    ceremony_seconds: int = 300

    def __post_init__(self) -> None:
        parts = urlsplit(self.origin)
        if parts.scheme != "https" or not parts.hostname or parts.port not in (None, 443):
            raise ConfigError("origin must be an https origin on the default port.")
        if parts.path not in ("", "/") or parts.query or parts.fragment or parts.username:
            raise ConfigError("origin must not contain a path, query or credentials.")
        if parts.hostname in LOOPBACK_HOSTS:
            raise ConfigError("origin must be the remote HTTPS hostname.")
        object.__setattr__(self, "origin", f"https://{parts.hostname}")
        object.__setattr__(self, "web_upstream", _loopback_url(self.web_upstream, "web_upstream"))
        object.__setattr__(self, "api_upstream", _loopback_url(self.api_upstream, "api_upstream"))
        if not 1024 <= self.port <= 65535:
            raise ConfigError("port must be an unprivileged TCP port.")
        if not 0 < self.session_idle_seconds <= self.session_absolute_seconds:
            raise ConfigError("Session idle timeout must be positive and within the absolute lifetime.")
        if not 60 <= self.invite_seconds <= 3600:
            raise ConfigError("Invites must expire between one minute and one hour.")

    @property
    def rp_id(self) -> str:
        host = urlsplit(self.origin).hostname
        assert host is not None
        return host

    @property
    def database(self) -> Path:
        return self.home / "auth.sqlite3"


def load_config(home: Path | None = None) -> GatewayConfig:
    root = home or default_home()
    path = root / CONFIG_FILE
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ConfigError(f"Remote access is not configured. Missing {path}.") from None
    gateway = raw.get("gateway", {})
    if not isinstance(gateway, dict) or not isinstance(raw.get("origin"), str):
        raise ConfigError("remote.json requires an origin and an optional gateway object.")
    allowed = {f for f in GatewayConfig.__dataclass_fields__ if f not in ("home", "origin")}
    unknown = set(gateway) - allowed
    if unknown:
        raise ConfigError(f"Unknown gateway settings: {', '.join(sorted(unknown))}.")
    return GatewayConfig(home=root, origin=raw["origin"], **gateway)
