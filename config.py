from __future__ import annotations

import importlib.util
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
INSTANCE_DIR = BASE_DIR / "instance"

WEAK_SECRET_KEYS = {
    "",
    "dev-only-change-me-in-env",
    "replace-with-a-strong-random-secret-key",
}


def _as_bool(value: str | None, default: bool = False) -> bool:
    if value is None or not value.strip():
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


def _as_int(value: str | None, default: int, minimum: int = 1) -> int:
    if value is None or not value.strip():
        return default
    try:
        parsed = int(value.strip())
    except ValueError:
        return default
    return max(minimum, parsed)


def _normalize_db_url(raw_url: str) -> str:
    url = raw_url.strip()
    if not url:
        return ""
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        has_psycopg2 = importlib.util.find_spec("psycopg2") is not None
        has_psycopg3 = importlib.util.find_spec("psycopg") is not None
        if not has_psycopg2 and has_psycopg3:
            url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


class Config:
    ENV_NAME = os.getenv("FLASK_ENV", "production").strip().lower()
    _IS_DEV_OR_TEST = ENV_NAME in {"development", "testing"}

    SECRET_KEY = os.getenv("SECRET_KEY", "").strip()
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    DEBUG = _as_bool(os.getenv("FLASK_DEBUG"), default=False)

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _as_bool(
        os.getenv("SESSION_COOKIE_SECURE"),
        default=not _IS_DEV_OR_TEST,
    )

    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"
    REMEMBER_COOKIE_SECURE = SESSION_COOKIE_SECURE

    TRUST_PROXY_COUNT = _as_int(
        os.getenv("TRUST_PROXY_COUNT"),
        default=0 if _IS_DEV_OR_TEST else 1,
        minimum=0,
    )

    CSRF_ENABLED = True
    RATELIMIT_ENABLED = True
    AUTH_LOGIN_LIMIT = _as_int(os.getenv("AUTH_LOGIN_LIMIT"), default=10, minimum=1)
    AUTH_REGISTER_LIMIT = _as_int(os.getenv("AUTH_REGISTER_LIMIT"), default=5, minimum=1)
    AUTH_WINDOW_SECONDS = _as_int(os.getenv("AUTH_WINDOW_SECONDS"), default=60, minimum=1)

    _db_url = _normalize_db_url(os.getenv("DATABASE_URL", ""))
    if _db_url:
        SQLALCHEMY_DATABASE_URI = _db_url
    else:
        INSTANCE_DIR.mkdir(parents=True, exist_ok=True)
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{(INSTANCE_DIR / 'expense_tracker.db').as_posix()}"
