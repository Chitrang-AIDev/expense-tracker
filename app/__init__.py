from __future__ import annotations

import mimetypes
mimetypes.add_type("application/javascript", ".js")

from flask import Flask, jsonify, redirect, request, url_for
from flask_login import LoginManager
from flask_sqlalchemy import SQLAlchemy
from sqlalchemy import event
from werkzeug.middleware.proxy_fix import ProxyFix
from config import Config, WEAK_SECRET_KEYS
from .security import init_security

db = SQLAlchemy()
login_manager = LoginManager()
login_manager.login_view = "auth.login"
login_manager.login_message_category = "warning"


def _is_api_request() -> bool:
    return request.path.startswith("/api/")


def _enable_sqlite_fks(dbapi_connection, _connection_record) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def create_app(config_class: type[Config] = Config) -> Flask:
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(config_class)

    if not app.config.get("TESTING"):
        env_name = str(app.config.get("ENV_NAME", "production")).strip().lower()
        secret = str(app.config.get("SECRET_KEY", "")).strip()
        if env_name not in {"development", "testing"} and (
            secret in WEAK_SECRET_KEYS or len(secret) < 32
        ):
            raise RuntimeError(
                "A strong SECRET_KEY (at least 32 characters) must be set outside development/testing."
            )
        if not secret:
            app.config["SECRET_KEY"] = "dev-only-change-me-in-env"

    proxy_hops = int(app.config.get("TRUST_PROXY_COUNT", 0) or 0)
    if proxy_hops > 0:
        app.wsgi_app = ProxyFix(
            app.wsgi_app,
            x_for=proxy_hops,
            x_proto=proxy_hops,
            x_host=proxy_hops,
        )

    db.init_app(app)
    login_manager.init_app(app)
    init_security(app)

    from .models import User

    @login_manager.user_loader
    def load_user(user_id: str) -> User | None:
        return db.session.get(User, int(user_id)) if user_id and user_id.isdigit() else None

    @login_manager.unauthorized_handler
    def handle_unauthorized():
        if _is_api_request():
            return jsonify({"error": "Authentication required."}), 401
        next_url = request.full_path if request.query_string else request.path
        return redirect(url_for("auth.login", next=next_url))

    for status_code, default_msg in (
        (400, "Bad request."),
        (403, "Forbidden."),
        (404, "Resource not found."),
        (405, "Method not allowed."),
        (429, "Too many requests."),
    ):
        def _make_handler(code: int, fallback: str):
            def _handler(err):
                if _is_api_request():
                    return jsonify({"error": getattr(err, "description", fallback)}), code
                return err
            return _handler
        app.errorhandler(status_code)(_make_handler(status_code, default_msg))

    @app.errorhandler(500)
    def handle_server_error(err):
        db.session.rollback()
        if _is_api_request():
            return jsonify({"error": "Internal server error."}), 500
        return err

    from .routes.auth import auth_bp
    from .routes.transactions import transactions_bp
    from .routes.analytics import analytics_bp
    from .routes.budgets import budgets_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(transactions_bp)
    app.register_blueprint(analytics_bp)
    app.register_blueprint(budgets_bp)

    with app.app_context():
        if db.engine.dialect.name == "sqlite" and not event.contains(
            db.engine, "connect", _enable_sqlite_fks
        ):
            event.listen(db.engine, "connect", _enable_sqlite_fks)
        db.create_all()

    return app
