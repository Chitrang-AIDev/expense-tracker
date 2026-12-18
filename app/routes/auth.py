from __future__ import annotations

import re
from urllib.parse import urlsplit
from flask import Blueprint, flash, jsonify, redirect, render_template, request, session, url_for
from flask_login import current_user, login_required, login_user, logout_user
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from app import db
from app.models import Category, DEFAULT_CATEGORIES, User
from app.security import get_csrf_token, rate_limit, rotate_csrf_token

auth_bp = Blueprint("auth", __name__)

USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,64}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _serialize_user(user: User) -> dict:
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "created_at": user.created_at.isoformat(),
    }


def _is_safe_next_url(target: str | None) -> bool:
    if (
        not isinstance(target, str)
        or not target.startswith("/")
        or target.startswith("//")
        or "\\" in target
        or any(ch in target for ch in ("\r", "\n", "\t"))
    ):
        return False
    parts = urlsplit(target)
    return not parts.scheme and not parts.netloc


def _register_user(username, email, password) -> tuple[User | None, str | None, int]:
    if not isinstance(username, str) or not isinstance(email, str) or not isinstance(password, str):
        return None, "Username, email, and password must be strings.", 400

    username = username.strip()
    email = email.strip().lower()

    if not USERNAME_RE.match(username):
        return None, "Username must be 3-64 characters using letters, numbers, or underscores.", 400
    if len(email) > 120 or not EMAIL_RE.match(email):
        return None, "Please provide a valid email address.", 400
    if len(password) < 8 or len(password) > 128:
        return None, "Password must be between 8 and 128 characters.", 400

    existing = db.session.scalar(
        select(User).where(
            or_(func.lower(User.username) == username.lower(), func.lower(User.email) == email)
        )
    )
    if existing is not None:
        return None, "Username or email is already registered.", 409

    user = User(username=username, email=email)
    user.set_password(password)
    try:
        db.session.add(user)
        db.session.flush()
        for name, kind in DEFAULT_CATEGORIES:
            db.session.add(Category(user_id=user.id, name=name, kind=kind))
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return None, "Username or email is already registered.", 409

    return user, None, 201


def _authenticate_user(identifier, password) -> User | None:
    if not isinstance(identifier, str) or not isinstance(password, str):
        return None
    ident = identifier.strip()
    if not ident or not password or len(password) > 128:
        return None

    user = db.session.scalar(
        select(User).where(
            or_(
                func.lower(User.username) == ident.lower(),
                func.lower(User.email) == ident.lower(),
            )
        )
    )
    if user is None or not user.check_password(password):
        return None
    return user


# --- JSON API Auth Routes ---

@auth_bp.route("/api/auth/register", methods=["POST"])
@rate_limit("register", "AUTH_REGISTER_LIMIT")
def api_register():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON body."}), 400

    user, err, status = _register_user(
        data.get("username"),
        data.get("email"),
        data.get("password"),
    )
    if err:
        return jsonify({"error": err}), status

    session.clear()
    login_user(user)
    token = rotate_csrf_token()
    return jsonify({"user": _serialize_user(user), "csrf_token": token}), 201


@auth_bp.route("/api/auth/login", methods=["POST"])
@rate_limit("login", "AUTH_LOGIN_LIMIT")
def api_login():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON body."}), 400

    identifier = None
    for key in ("username", "email", "identifier"):
        if key in data and data[key] is not None:
            if not isinstance(data[key], str):
                return jsonify({"error": f"{key} must be a string."}), 400
            if identifier is None and data[key].strip():
                identifier = data[key]

    password = data.get("password")
    if password is not None and not isinstance(password, str):
        return jsonify({"error": "password must be a string."}), 400

    if "remember" in data and not isinstance(data["remember"], bool):
        return jsonify({"error": "remember must be a boolean."}), 400

    user = _authenticate_user(identifier or "", password or "")
    if user is None:
        return jsonify({"error": "Invalid credentials."}), 401

    remember = data.get("remember", False) is True
    session.clear()
    login_user(user, remember=remember)
    token = rotate_csrf_token()
    return jsonify({"user": _serialize_user(user), "csrf_token": token}), 200


@auth_bp.route("/api/auth/logout", methods=["POST"])
@login_required
def api_logout():
    logout_user()
    session.clear()
    rotate_csrf_token()
    return jsonify({"message": "Logged out."}), 200


@auth_bp.route("/api/auth/me", methods=["GET"])
@login_required
def api_me():
    return jsonify({"user": _serialize_user(current_user), "csrf_token": get_csrf_token()}), 200


# --- HTML Form Auth Routes ---

@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("transactions.index"))

    if request.method == "POST":
        return _handle_register_post()

    return render_template("auth/register.html")


@rate_limit("register", "AUTH_REGISTER_LIMIT")
def _handle_register_post():
    user, err, _ = _register_user(
        request.form.get("username", ""),
        request.form.get("email", ""),
        request.form.get("password", ""),
    )
    if err:
        flash(err, "danger")
        return render_template("auth/register.html"), 400

    session.clear()
    login_user(user)
    rotate_csrf_token()
    flash("Account created successfully.", "success")
    return redirect(url_for("transactions.index"))


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("transactions.index"))

    if request.method == "POST":
        return _handle_login_post()

    return render_template("auth/login.html")


@rate_limit("login", "AUTH_LOGIN_LIMIT")
def _handle_login_post():
    identifier = request.form.get("identifier") or request.form.get("username") or ""
    user = _authenticate_user(identifier, request.form.get("password", ""))
    if user is None:
        flash("Invalid username/email or password.", "danger")
        return render_template("auth/login.html"), 401

    remember = request.form.get("remember") == "on"
    next_url = request.args.get("next") or request.form.get("next")
    session.clear()
    login_user(user, remember=remember)
    rotate_csrf_token()
    if _is_safe_next_url(next_url):
        return redirect(next_url)
    return redirect(url_for("transactions.index"))


@auth_bp.route("/logout", methods=["POST"])
@login_required
def logout():
    logout_user()
    session.clear()
    rotate_csrf_token()
    flash("You have been logged out.", "info")
    return redirect(url_for("auth.login"))
