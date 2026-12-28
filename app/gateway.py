import json
import threading
import time
from collections import deque

from . import observability
from .config import Settings

SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"no-referrer"),
    (b"content-security-policy", b"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"),
]

WAF_PATTERNS = (b"../", b"..\\", b"%2e%2e", b"<script", b"union select", b"\x00")


class RateLimiter:
    def __init__(self, per_minute: int):
        self.per_minute = per_minute
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def allow(self, key: str) -> tuple[bool, int]:
        now = time.monotonic()
        with self._lock:
            if len(self._hits) > 4096:
                stale = [k for k, q in self._hits.items() if not q or q[-1] <= now - 60]
                for k in stale:
                    del self._hits[k]
            bucket = self._hits.setdefault(key, deque())
            while bucket and bucket[0] <= now - 60:
                bucket.popleft()
            if len(bucket) >= self.per_minute:
                return False, max(1, int(bucket[0] + 60 - now) + 1)
            bucket.append(now)
            return True, 0

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


async def _send_json(send, status: int, payload: dict, request_id: str, extra_headers: list[tuple[bytes, bytes]] | None = None):
    body = json.dumps(payload).encode()
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode()),
        (b"x-request-id", request_id.encode()),
    ] + SECURITY_HEADERS + list(extra_headers or [])
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class GatewayMiddleware:
    """Rate limiting, payload filtering, body cap and security headers in front of every route."""

    def __init__(self, app, settings: Settings, limiter: RateLimiter):
        self.app = app
        self.settings = settings
        self.limiter = limiter

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = observability.new_request_id()
        token = observability.request_id_var.set(request_id)
        started = time.perf_counter()
        status = 500
        try:
            method = scope["method"]
            path = scope["path"]
            raw_target = ((scope.get("raw_path") or path.encode("latin-1")) + b"?" + scope.get("query_string", b"")).lower()

            if any(pattern in raw_target for pattern in WAF_PATTERNS):
                status = 400
                await _send_json(send, status, {"detail": "Request blocked by gateway filter"}, request_id)
                return

            headers = {k.lower(): v for k, v in scope.get("headers", [])}
            length = headers.get(b"content-length")
            if length is not None and (not length.decode("latin-1").strip().isdigit() or int(length) > self.settings.max_request_bytes):
                status = 413
                await _send_json(send, status, {"detail": "Request body too large"}, request_id)
                return

            if path.startswith("/api/") and path != "/api/health":
                client = scope.get("client")
                key = f"{client[0] if client else 'unknown'}:{path}"
                allowed, retry_after = self.limiter.allow(key)
                if not allowed:
                    status = 429
                    await _send_json(
                        send,
                        status,
                        {"detail": "Rate limit exceeded. Try again in a minute."},
                        request_id,
                        [(b"retry-after", str(retry_after).encode())],
                    )
                    return

            receive_to_use = receive
            if method in ("POST", "PUT", "PATCH"):
                body = b""
                while True:
                    message = await receive()
                    if message["type"] != "http.request":
                        break
                    body += message.get("body", b"")
                    if len(body) > self.settings.max_request_bytes:
                        status = 413
                        await _send_json(send, status, {"detail": "Request body too large"}, request_id)
                        return
                    if not message.get("more_body", False):
                        break
                delivered = False

                async def replay_receive():
                    nonlocal delivered
                    if not delivered:
                        delivered = True
                        return {"type": "http.request", "body": body, "more_body": False}
                    return await receive()

                receive_to_use = replay_receive

            response_started = False

            async def send_with_headers(message):
                nonlocal status, response_started
                if message["type"] == "http.response.start":
                    status = message["status"]
                    response_started = True
                    message["headers"] = (
                        list(message.get("headers", []))
                        + SECURITY_HEADERS
                        + [(b"x-request-id", request_id.encode())]
                    )
                await send(message)

            try:
                await self.app(scope, receive_to_use, send_with_headers)
            except Exception as exc:
                observability.log_event("error.unhandled", path=path, error=f"{type(exc).__name__}: {exc}")
                if not response_started:
                    status = 500
                    await _send_json(send, 500, {"detail": "Internal server error"}, request_id)
        finally:
            observability.log_event(
                "http.request",
                method=scope.get("method"),
                path=scope.get("path"),
                status=status,
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
            )
            observability.request_id_var.reset(token)
