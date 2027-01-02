"""Same-origin gateway: Passkey authentication in front of the loopback Nexus web app and API.

Funnel publishes only this process. Upstream services stay on loopback and keep their own
catalog, retention and no-store checks. Every private path requires a valid session for the selected gateway.
"""

import json
import logging
import re
import time
from collections import defaultdict, deque
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from importlib import resources
from typing import Any
from urllib.parse import quote, urlsplit

import httpx
from starlette.applications import Starlette
from starlette.background import BackgroundTask
from starlette.datastructures import Headers, MutableHeaders
from starlette.requests import Request
from starlette.responses import (
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
    Response,
    StreamingResponse,
)
from starlette.routing import Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from nexus_gateway import passkeys
from nexus_gateway.config import LOOPBACK_HOSTS, GatewayConfig, load_config
from nexus_gateway.review import LIFETIME, REVIEW_COOKIE, ReviewStore
from nexus_gateway.store import AuthStore, Clock, StoreError

logger = logging.getLogger("nexus_gateway")

COOKIE = "__Host-nexus_session"
HEALTH_PATH = "/_gateway/health"
DEFAULT_NEXT = "/draft/preparation"
MAX_BODY = 64 * 1024
PUBLIC_WEB_PATHS = frozenset(
    {"/manifest.webmanifest", "/icons/nexus-192.png", "/icons/nexus-512.png", "/apple-touch-icon.png"}
)
IDENTIFIER = r"[A-Za-z0-9_.:-]{1,128}"
API_GET = re.compile(
    rf"^/enrichment/(filters|role-coverage|matches|matches/{IDENTIFIER}|series/{IDENTIFIER})$"
)
API_POST = re.compile(
    r"^/enrichment/draft/v1/(options|preparation|lineups|evidence|fearless-risk|standard-risk|ban-clean)$"
)
FORWARD_HEADERS = frozenset(
    {
        "accept",
        "accept-encoding",
        "accept-language",
        "content-type",
        "if-none-match",
        "if-modified-since",
        "rsc",
        "next-router-state-tree",
        "next-router-prefetch",
        "next-router-segment-prefetch",
        "next-url",
        "purpose",
        "sec-purpose",
        "user-agent",
    }
)
DROP_RESPONSE_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-connection",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
        "set-cookie",
        "server",
        "x-powered-by",
        "content-security-policy",
        "access-control-allow-origin",
        "access-control-allow-credentials",
        "x-nexus-api-mode",
    }
)
APP_CSP = (
    "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; manifest-src 'self'; "
    "worker-src 'none'; object-src 'none'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
)
AUTH_CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; "
    "manifest-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
)
SECURITY_HEADERS = {
    "strict-transport-security": "max-age=15552000",
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
    "cross-origin-opener-policy": "same-origin",
    "cross-origin-resource-policy": "same-origin",
    "permissions-policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=(), interest-cohort=()",
    "x-robots-tag": "noindex, nofollow",
}
ASSETS = {"passkey.js": "text/javascript; charset=utf-8", "auth.css": "text/css; charset=utf-8"}


class RateLimiter:
    """In-memory sliding window. It bounds authentication attempts per client hint and globally."""

    def __init__(self, per_client: int, total: int, window: float, clock: Clock) -> None:
        self.per_client = per_client
        self.total = total
        self.window = window
        self.clock = clock
        self.hits: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, client: str) -> bool:
        now = self.clock()
        for key, limit in ((f"client:{client}", self.per_client), ("total", self.total)):
            hits = self.hits[key]
            while hits and hits[0] <= now - self.window:
                hits.popleft()
            if len(hits) >= limit:
                return False
        self.hits[f"client:{client}"].append(now)
        self.hits["total"].append(now)
        if len(self.hits) > 2048:
            for key in [k for k, v in self.hits.items() if not v]:
                del self.hits[key]
        return True


def request_host(headers: Headers) -> str | None:
    host = urlsplit(f"//{headers.get('host', '')}").hostname
    if host in LOOPBACK_HOSTS and headers.get("x-forwarded-host"):
        host = urlsplit(f"//{headers['x-forwarded-host'].split(',')[0].strip()}").hostname
    return host


def safe_next(value: str | None) -> str:
    if (
        not value
        or len(value) > 512
        or not value.startswith("/")
        or value.startswith(("//", "/\\", "/auth/", "/api/", HEALTH_PATH))
        or any(ch in value for ch in "\\\r\n\t")
    ):
        return DEFAULT_NEXT
    return value


class Guard:
    """Rejects unexpected hosts and stamps security and cache headers on every response."""

    def __init__(self, app: ASGIApp, config: GatewayConfig) -> None:
        self.app = app
        self.config = config

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":
            await send({"type": "websocket.close", "code": 1008})
            return
        headers = Headers(scope=scope)
        host = request_host(headers)
        path: str = scope["path"]
        direct_host = urlsplit(f"//{headers.get('host', '')}").hostname
        loopback_health = path == HEALTH_PATH and direct_host in LOOPBACK_HOSTS
        if host != self.config.rp_id and not loopback_health:
            response = PlainTextResponse("Misdirected request.", 421)
            await self._stamp(response)(scope, receive, send)
            return

        async def stamped(message: Message) -> None:
            if message["type"] == "http.response.start":
                out = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    out[name] = value
                if "content-security-policy" not in out:
                    out["content-security-policy"] = APP_CSP
                static = path.startswith("/_next/static/") and message["status"] == 200
                out["cache-control"] = "private, max-age=604800, immutable" if static else "no-store"
                if not static:
                    out["pragma"] = "no-cache"
            await send(message)

        await self.app(scope, receive, stamped)

    def _stamp(self, response: Response) -> Response:
        response.headers.update(SECURITY_HEADERS)
        response.headers["cache-control"] = "no-store"
        response.headers["content-security-policy"] = AUTH_CSP
        return response


def _client_hint(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    return forwarded.split(",")[0].strip()[:64] or (request.client.host if request.client else "unknown")


def _json_error(status: int, detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail}, status)


def _auth_response(response: Response) -> Response:
    response.headers["content-security-policy"] = AUTH_CSP
    return response


def _page(name: str) -> str:
    return resources.files("nexus_gateway").joinpath("static", name).read_text(encoding="utf-8")


def create_app(
    config: GatewayConfig,
    store: AuthStore | None = None,
    *,
    clock: Clock = time.time,
    transport: httpx.AsyncBaseTransport | None = None,
    attempts_per_minute: int = 10,
    review: ReviewStore | None = None,
    draft_only: bool = False,
    public_summary: bool = False,
) -> ASGIApp:
    if public_summary and not draft_only:
        raise ValueError("Public mode requires the restricted draft API")
    public_limit = RateLimiter(240, 480, 60, clock)
    if draft_only and not review:
        raise ValueError("Draft-only routing requires an isolated review store.")
    if review and (store or review.origin != config.origin):
        raise ValueError("Invalid reviewer configuration.")
    owner = None if review else store or AuthStore(config.database, clock)
    cookie = REVIEW_COOKIE if review else COOKIE

    def auth() -> AuthStore:
        if owner is None:
            raise RuntimeError("Owner authentication disabled.")
        return owner

    # Authentication entry points share a per-client and global request limit.
    limiter = RateLimiter(
        per_client=attempts_per_minute, total=attempts_per_minute * 4, window=60.0, clock=clock
    )
    clients = {
        name: httpx.AsyncClient(
            base_url=base,
            transport=transport,
            timeout=httpx.Timeout(90.0, connect=5.0),
            follow_redirects=False,
            trust_env=False,
        )
        for name, base in (("web", config.web_upstream), ("api", config.api_upstream))
    }

    def authenticated(request: Request) -> bool:
        token = request.cookies.get(cookie)
        if not token or len(token) > 128:
            return False
        if review:
            return review.valid(token)
        return auth().validate_session(token, config.session_idle_seconds, config.rp_id)

    def same_origin(request: Request) -> bool:
        return request.headers.get("origin") == config.origin

    async def read_json(request: Request, limited: bool = False) -> dict[str, Any] | Response:
        if not same_origin(request):
            return _json_error(403, "Request origin is not allowed.")
        if limited and not limiter.allow(_client_hint(request)):
            return _json_error(429, "Too many attempts. Wait a minute and try again.")
        if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
            return _json_error(415, "Expected JSON.")
        body = await _read_body(request)
        if body is None:
            return _json_error(413, "Request is too large.")
        try:
            value = json.loads(body)
        except ValueError:
            return _json_error(400, "Malformed request.")
        if not isinstance(value, dict):
            return _json_error(400, "Malformed request.")
        return value

    def failure(error: passkeys.AuthenticationFailed, stage: str) -> JSONResponse:
        logger.warning("auth_failed stage=%s reason=%s", stage, error.reason)
        return _json_error(400, "Passkey verification failed. Start again.")

    def session_response(request: Request, credential_id: bytes, next_value: object) -> Response:
        previous = request.cookies.get(cookie)
        token = auth().create_session(
            credential_id,
            config.session_absolute_seconds,
            previous if previous and len(previous) <= 128 else None,
        )
        next_path = safe_next(next_value if isinstance(next_value, str) else None)
        response = JSONResponse({"ok": True, "next": next_path})
        response.set_cookie(
            COOKIE,
            token,
            max_age=config.session_absolute_seconds,
            path="/",
            secure=True,
            httponly=True,
            samesite="lax",
        )
        logger.info("auth_succeeded")
        return response

    async def health(_: Request) -> Response:
        return PlainTextResponse("ok")

    async def login_page(request: Request) -> Response:
        if authenticated(request):
            return RedirectResponse(safe_next(request.query_params.get("next")), 303)
        return _auth_response(HTMLResponse(_page("review.html" if review else "login.html")))

    async def review_login(request: Request) -> Response:
        if not review:
            return _json_error(404, "Not found.")
        body = await read_json(request, limited=True)
        if isinstance(body, Response):
            return body
        token = review.sign_in(body.get("code"), request.cookies.get(cookie))
        if not token:
            return _json_error(401, "Code invalid or expired.")
        response = JSONResponse({"ok": True})
        response.set_cookie(cookie, token, max_age=LIFETIME, path="/", secure=True, httponly=True,
                            samesite="lax")
        return _auth_response(response)

    async def enroll_page(_: Request) -> Response:
        return _auth_response(HTMLResponse(_page("enroll.html")))

    async def asset(request: Request) -> Response:
        name = request.path_params["name"]
        if review and name == "review.js":
            return _auth_response(Response(_page(name), media_type="text/javascript"))
        if name not in ASSETS or (review and name != "auth.css"):
            return PlainTextResponse("Not found.", 404)
        return _auth_response(Response(_page(name), media_type=ASSETS[name]))

    async def login_options(request: Request) -> Response:
        body = await read_json(request, limited=True)
        if isinstance(body, Response):
            return body
        try:
            return JSONResponse(passkeys.authentication_options(auth(), config))
        except passkeys.AuthenticationFailed as error:
            return failure(error, "login_options")

    async def login_verify(request: Request) -> Response:
        body = await read_json(request)
        if isinstance(body, Response):
            return body
        ceremony = body.get("ceremony")
        if not isinstance(ceremony, str) or len(ceremony) > 128:
            return _json_error(400, "Malformed request.")
        try:
            credential_id = passkeys.authenticate(auth(), config, ceremony, body.get("credential"))
        except passkeys.AuthenticationFailed as error:
            return failure(error, "login")
        return session_response(request, credential_id, body.get("next"))

    async def pin_login(request: Request) -> Response:
        body = await read_json(request, limited=True)
        if isinstance(body, Response):
            return body
        pin = body.get("pin")
        try:
            credential_id = auth().verify_pin(pin, config.rp_id)
        except StoreError as error:
            reason = str(error)
            logger.warning("auth_failed stage=pin reason=%s", reason)
            if reason == "pin_locked":
                return _json_error(423, "PIN access is locked. Unlock it on the Nexus computer.")
            if reason == "invalid_pin":
                return _json_error(400, "Enter a valid PIN.")
            return _json_error(401, "PIN sign-in is unavailable or the PIN is incorrect.")
        return session_response(request, credential_id, body.get("next"))

    async def register_options(request: Request) -> Response:
        body = await read_json(request, limited=True)
        if isinstance(body, Response):
            return body
        invite = body.get("invite")
        if not isinstance(invite, str) or not 20 <= len(invite) <= 128:
            return _json_error(400, "This invitation is invalid or has expired.")
        try:
            return JSONResponse(passkeys.registration_options(auth(), config, invite))
        except passkeys.AuthenticationFailed as error:
            logger.warning("auth_failed stage=register_options reason=%s", error.reason)
            return _json_error(400, "This invitation is invalid or has expired.")

    async def register_verify(request: Request) -> Response:
        body = await read_json(request)
        if isinstance(body, Response):
            return body
        ceremony = body.get("ceremony")
        if not isinstance(ceremony, str) or len(ceremony) > 128:
            return _json_error(400, "Malformed request.")
        try:
            label = passkeys.register(auth(), config, ceremony, body.get("credential"))
        except passkeys.AuthenticationFailed as error:
            return failure(error, "register")
        logger.info("credential_registered")
        return JSONResponse({"ok": True, "label": label})

    async def logout(request: Request) -> Response:
        if not same_origin(request):
            return _json_error(403, "Request origin is not allowed.")
        token = request.cookies.get(cookie)
        if token and len(token) <= 128:
            if review:
                review.sign_out(token)
            else:
                auth().revoke_session(token)
        response = RedirectResponse("/auth/login?signed_out=1", 303)
        response.delete_cookie(cookie, path="/", secure=True, httponly=True, samesite="lax")
        if review:
            response.headers["clear-site-data"] = '"cache", "storage"'
        return _auth_response(response)

    async def proxy(request: Request, name: str, target: bytes) -> Response:
        body: bytes | None = None
        if request.method == "POST":
            body = await _read_body(request)
            if body is None:
                return _json_error(413, "Request is too large.")
        query = request.scope.get("query_string", b"")
        url = target.decode("ascii") + (f"?{query.decode('ascii')}" if query else "")
        headers = [(k, v) for k, v in request.headers.items() if k in FORWARD_HEADERS]
        client = clients[name]
        try:
            forwarded = client.build_request(request.method, url, headers=headers, content=body)
            # The shared HTTP client can add cookies from an earlier upstream response
            # after inbound headers have been filtered. Strip them on the final request.
            forwarded.headers.pop("cookie", None)
            upstream = await client.send(forwarded, stream=True)
        except httpx.HTTPError:
            logger.warning("upstream_unavailable upstream=%s", name)
            return _json_error(502, "Nexus is starting or temporarily unavailable. Try again shortly.")
        out = [(k, v) for k, v in upstream.headers.multi_items() if k.lower() not in DROP_RESPONSE_HEADERS]
        location = upstream.headers.get("location")
        if location:
            parts = urlsplit(location)
            if parts.scheme or parts.netloc:
                base = config.web_upstream if name == "web" else config.api_upstream
                local = location.startswith(base + "/") or location == base
                out = [(k, v) for k, v in out if k.lower() != "location"]
                path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
                out.append(("location", path if local else DEFAULT_NEXT))
        if upstream.is_stream_consumed:
            # Some transports read the body eagerly. httpx then holds decoded content only.
            drop = {"content-encoding", "content-length"}
            out = [(k, v) for k, v in out if k.lower() not in drop]
            out.append(("content-length", str(len(upstream.content))))
            response: Response = Response(upstream.content, status_code=upstream.status_code)
        else:
            response = StreamingResponse(
                upstream.aiter_raw(),
                status_code=upstream.status_code,
                background=BackgroundTask(upstream.aclose),
            )
        response.raw_headers = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in out]
        return response

    async def dispatch(request: Request) -> Response:
        raw: bytes = request.scope.get("raw_path") or request.url.path.encode("ascii", "ignore")
        lowered = raw.lower()
        if b".." in raw or b"\\" in raw or b"%2f" in lowered or b"%5c" in lowered or b"%2e" in lowered:
            return _json_error(400, "Invalid path.")
        path = request.url.path
        if path in PUBLIC_WEB_PATHS and request.method in ("GET", "HEAD"):
            return await proxy(request, "web", raw)
        if public_summary and path in ("/", "/auth/login"):
            return RedirectResponse(DEFAULT_NEXT, 303)
        if not public_summary and not authenticated(request):
            navigation = (
                request.method == "GET"
                and (
                    request.headers.get("sec-fetch-mode") == "navigate"
                    or "text/html" in request.headers.get("accept", "")
                )
                and not path.startswith("/api/")
            )
            if navigation:
                target = safe_next(path + (f"?{request.url.query}" if request.url.query else ""))
                return RedirectResponse(f"/auth/login?next={quote(target, safe='')}", 303)
            return _json_error(401, "Authentication required.")
        if path.startswith("/api/"):
            api_path = path[len("/api") :]
            if public_summary:
                if api_path.endswith("/evidence") or raw != path.encode() or request.url.query:
                    return _json_error(404, "Not found.")
                if not public_limit.allow(_client_hint(request)):
                    return _json_error(429, "Please wait a minute and retry.")
            allowed = (not draft_only and request.method == "GET" and API_GET.fullmatch(api_path)) or (
                request.method == "POST" and API_POST.fullmatch(api_path)
            )
            if not allowed:
                return _json_error(404, "Not found.")
            if request.method == "POST" and not same_origin(request):
                return _json_error(403, "Request origin is not allowed.")
            return await proxy(request, "api", raw[len(b"/api") :])
        if request.method not in ("GET", "HEAD"):
            return _json_error(405, "Method not allowed.")
        if draft_only and not (
            path in (DEFAULT_NEXT, "/draft/simulator", "/draft/badges", "/grid-attribution.png")
            or path.startswith(("/_next/static/", "/icons/", "/portraits/"))
        ):
            return RedirectResponse(DEFAULT_NEXT, 303)
        return await proxy(request, "web", raw)

    async def not_found(_: Request) -> Response:
        return _json_error(404, "Not found.")

    @asynccontextmanager
    async def lifespan(_: Starlette) -> AsyncIterator[None]:
        yield
        for client in clients.values():
            await client.aclose()

    sign_in = [Route("/auth/review", review_login, methods=["POST"])] if review else [
        Route("/auth/enroll", enroll_page, methods=["GET"]),
        Route("/auth/login/options", login_options, methods=["POST"]),
        Route("/auth/login/verify", login_verify, methods=["POST"]),
        Route("/auth/pin", pin_login, methods=["POST"]),
        Route("/auth/register/options", register_options, methods=["POST"]),
        Route("/auth/register/verify", register_verify, methods=["POST"]),
    ]
    routes = [
        Route(HEALTH_PATH, health, methods=["GET"]),
        Route("/auth/login", login_page, methods=["GET"]),
        *sign_in,
        Route("/auth/assets/{name}", asset, methods=["GET"]),
        Route("/auth/logout", logout, methods=["POST"]),
        Route("/auth/{rest:path}", not_found, methods=["GET", "POST"]),
        Route("/{rest:path}", dispatch, methods=["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]),
    ]
    if public_summary:
        routes = [routes[0], routes[-1]]
    app = Starlette(routes=routes, lifespan=lifespan)
    return Guard(app, config)


async def _read_body(request: Request) -> bytes | None:
    declared = request.headers.get("content-length")
    if declared and (not declared.isdigit() or int(declared) > MAX_BODY):
        return None
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_BODY:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


def create_from_environment() -> ASGIApp:
    # The supervisor adds timestamps. Request URLs can carry private identifiers, so the HTTP
    # client libraries log warnings only.
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)
    return create_app(load_config())
