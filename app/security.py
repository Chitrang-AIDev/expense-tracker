from __future__ import annotations

import hmac
import secrets
import threading
import time
from collections import defaultdict, deque
from functools import wraps
from urllib.parse import urlsplit
from flask import Flask, abort, current_app, flash, jsonify, make_response, render_template, request, session
from flask_login import current_user

CSRF_SESSION_KEY = "_csrf_token"
CSRF_EXEMPT_PUBLIC_JSON = {"/api/auth/login", "/api/auth/register"}
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
MAX_RATE_BUCKETS = 512

CSP_POLICY = (
    "default-src 'self'; "
    "script-src 'self' https://cdn.jsdelivr.net; "
    "style-src 'self' 'unsafe-inline' https://cdn.jsdelivr.net; "
    "img-src 'self' data:; "
    "font-src 'self' https://cdn.jsdelivr.net; "
    "connect-src 'self'; "
    "frame-ancestors 'none'; "
    "base-uri 'self'; "
    "form-action 'self'"
)

_rate_lock = threading.Lock()
_rate_buckets: dict[tuple[str, str], deque[float]] = defaultdict(deque)


def get_csrf_token() -> str:
    token = session.get(CSRF_SESSION_KEY)
    if not isinstance(token, str) or len(token) < 32:
        token = secrets.token_urlsafe(32)
        session[CSRF_SESSION_KEY] = token
    return token


def rotate_csrf_token() -> str:
    token = secrets.token_urlsafe(32)
    session[CSRF_SESSION_KEY] = token
    return token


def reset_rate_limits() -> None:
    with _rate_lock:
        _rate_buckets.clear()


def _prune_stale_buckets(now: float, window_seconds: int) -> None:
    cutoff = now - window_seconds
    stale_keys = []
    for k, dq in _rate_buckets.items():
        while dq and dq[0] <= cutoff:
            dq.popleft()
        if not dq:
            stale_keys.append(k)
    for k in stale_keys:
        del _rate_buckets[k]


def _check_rate_limit(bucket: str, max_hits: int, window_seconds: int) -> int:
    """Return 0 if allowed, otherwise Retry-After seconds."""
    client_ip = request.remote_addr or "unknown"
    key = (bucket, client_ip)
    now = time.monotonic()
    cutoff = now - window_seconds

    with _rate_lock:
        if len(_rate_buckets) > MAX_RATE_BUCKETS:
            _prune_stale_buckets(now, window_seconds)
        dq = _rate_buckets[key]
        while dq and dq[0] <= cutoff:
            dq.popleft()
        if len(dq) >= max_hits:
            return max(1, int(dq[0] + window_seconds - now) + 1)
        dq.append(now)
    return 0


def rate_limit(bucket: str, limit_cfg_key: str):
    """Apply per-IP sliding-window rate limiting to a route."""
    def decorator(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            if not current_app.config.get("RATELIMIT_ENABLED", True):
                return fn(*args, **kwargs)
            max_hits = max(1, int(current_app.config.get(limit_cfg_key, 10)))
            window_s = max(1, int(current_app.config.get("AUTH_WINDOW_SECONDS", 60)))
            retry_after = _check_rate_limit(bucket, max_hits, window_s)
            if retry_after > 0:
                msg = f"Too many requests. Try again in {retry_after} seconds."
                if request.path.startswith("/api/"):
                    resp = make_response(jsonify({"error": msg}), 429)
                else:
                    template = "auth/register.html" if request.path == "/register" else "auth/login.html"
                    flash(msg, "danger")
                    resp = make_response(render_template(template), 429)
                resp.headers["Retry-After"] = str(retry_after)
                return resp
            return fn(*args, **kwargs)
        return wrapper
    return decorator


def _validate_same_origin() -> None:
    origin = request.headers.get("Origin")
    if origin is not None:
        cleaned = origin.strip()
        parsed = urlsplit(cleaned)
        if (
            not cleaned
            or cleaned.lower() == "null"
            or parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.netloc.lower() != request.host.lower()
        ):
            abort(403, description="Cross-origin request blocked.")

    fetch_site = request.headers.get("Sec-Fetch-Site", "").strip().lower()
    if fetch_site == "cross-site":
        abort(403, description="Cross-site request blocked.")


def init_security(app: Flask) -> None:
    @app.context_processor
    def _inject_csrf():
        return {"csrf_token": get_csrf_token}

    @app.before_request
    def _enforce_csrf():
        if not app.config.get("CSRF_ENABLED", True):
            return
        if request.method in SAFE_METHODS:
            return

        if request.path in CSRF_EXEMPT_PUBLIC_JSON:
            _validate_same_origin()
            return

        # Let unauthenticated API requests reach @login_required for 401
        if request.path.startswith("/api/") and not current_user.is_authenticated:
            return

        expected = session.get(CSRF_SESSION_KEY)
        provided = (
            request.headers.get("X-CSRF-Token")
            or request.form.get("csrf_token")
            or ""
        )
        if not isinstance(expected, str) or not provided or not hmac.compare_digest(expected, provided):
            abort(403, description="Invalid or missing CSRF token.")

    @app.after_request
    def _add_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Content-Security-Policy", CSP_POLICY)

        if request.path.startswith("/api/auth/"):
            response.headers.setdefault("Cache-Control", "no-store")

        env_name = str(app.config.get("ENV_NAME", "production")).strip().lower()
        if (
            env_name not in {"development", "testing"}
            and app.config.get("SESSION_COOKIE_SECURE")
        ):
            response.headers.setdefault(
                "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
            )
        return response
