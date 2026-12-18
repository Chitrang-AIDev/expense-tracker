from __future__ import annotations

import csv
import io
import os
import re
import subprocess
import sys
import pytest
from app import create_app, db
from app.routes.transactions import _csv_safe_cell
from app.security import reset_rate_limits
from config import Config, _normalize_db_url


@pytest.fixture
def app(tmp_path):
    reset_rate_limits()
    db_file = tmp_path / "test_expenses.db"

    class TestConfig(Config):
        TESTING = True
        ENV_NAME = "testing"
        SECRET_KEY = "pytest-secret-key"
        SESSION_COOKIE_SECURE = False
        RATELIMIT_ENABLED = False
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{db_file.as_posix()}"

    application = create_app(TestConfig)
    yield application
    with application.app_context():
        db.session.remove()
        db.drop_all()
    reset_rate_limits()


def _register(client, username: str, email: str, password: str = "Password123!"):
    return client.post(
        "/api/auth/register",
        json={"username": username, "email": email, "password": password},
    )


def _auth_headers(resp) -> dict[str, str]:
    token = resp.get_json()["csrf_token"]
    return {"X-CSRF-Token": token}


def _extract_form_csrf(html: str) -> str:
    match = re.search(r'name="csrf_token"\s+value="([^"]+)"', html)
    assert match, "Expected hidden csrf_token input in HTML form"
    return match.group(1)


def _get_category_id(client, name: str, kind: str) -> int:
    res = client.get(f"/api/categories?kind={kind}")
    assert res.status_code == 200
    return next(c["id"] for c in res.get_json()["items"] if c["name"] == name)


def test_health_and_unauthenticated_protection(app):
    client = app.test_client()
    assert client.get("/api/health").status_code == 200
    for ep in (
        "/api/auth/me",
        "/api/transactions",
        "/api/transactions/export",
        "/api/categories",
        "/api/budgets",
        "/api/summary",
        "/api/analytics/overview",
    ):
        assert client.get(ep).status_code == 401, f"Expected 401 on {ep}"

    home = client.get("/")
    assert home.status_code == 302
    assert "/login" in home.headers["Location"]


def test_register_login_logout_and_duplicate_rejection(app):
    client = app.test_client()
    r1 = _register(client, "alice", "alice@example.com")
    assert r1.status_code == 201
    hdr = _auth_headers(r1)
    assert client.get("/api/auth/me").get_json()["user"]["username"] == "alice"

    assert _register(client, "alice", "other@example.com").status_code == 409
    assert _register(client, "other", "alice@example.com").status_code == 409

    # Logout requires CSRF and clears session
    assert client.post("/api/auth/logout").status_code == 403
    assert client.post("/api/auth/logout", headers=hdr).status_code == 200
    assert client.get("/api/auth/me").status_code == 401

    assert client.post("/api/auth/login", json={"identifier": "alice", "password": "wrong"}).status_code == 401
    r2 = client.post("/api/auth/login", json={"identifier": "alice@example.com", "password": "Password123!"})
    assert r2.status_code == 200
    assert r2.get_json()["csrf_token"] != hdr["X-CSRF-Token"]


def test_html_auth_forms_csrf_and_open_redirect(app):
    client = app.test_client()

    reg_html = client.get("/register").data.decode("utf-8")
    assert "chart.umd.min.js" not in reg_html
    reg_csrf = _extract_form_csrf(reg_html)

    # Missing CSRF rejected
    assert client.post(
        "/register",
        data={"username": "htmluser", "email": "html@example.com", "password": "Password123!"},
    ).status_code == 403

    # Valid registration redirects to dashboard
    reg_res = client.post(
        "/register",
        data={
            "csrf_token": reg_csrf,
            "username": "htmluser",
            "email": "html@example.com",
            "password": "Password123!",
        },
        follow_redirects=False,
    )
    assert reg_res.status_code == 302
    assert reg_res.headers["Location"] == "/"

    # Dashboard logout requires CSRF token from rendered page
    dash_html = client.get("/").data.decode("utf-8")
    logout_csrf = _extract_form_csrf(dash_html)
    assert client.post("/logout").status_code == 403
    out_res = client.post("/logout", data={"csrf_token": logout_csrf}, follow_redirects=False)
    assert out_res.status_code == 302
    assert "/login" in out_res.headers["Location"]

    # Login rejects external ?next= open redirect and redirects safely to /
    login_html = client.get("/login").data.decode("utf-8")
    assert "chart.umd.min.js" not in login_html
    login_csrf = _extract_form_csrf(login_html)
    res = client.post(
        "/login?next=https://evil.example/phish",
        data={"csrf_token": login_csrf, "identifier": "htmluser", "password": "Password123!"},
        follow_redirects=False,
    )
    assert res.status_code == 302
    assert res.headers["Location"] == "/"


def test_fail_closed_secret_key_and_prod_cookie_defaults():
    class BadProdConfig(Config):
        ENV_NAME = "production"
        SECRET_KEY = "replace-with-a-strong-random-secret-key"
        SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"

    with pytest.raises(RuntimeError):
        create_app(BadProdConfig)

    # Check default production cookie flags in clean env without SESSION_COOKIE_SECURE
    clean_env = {k: v for k, v in os.environ.items() if k != "SESSION_COOKIE_SECURE"}
    clean_env["FLASK_ENV"] = "production"
    probe = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from config import Config; "
                "assert Config.SESSION_COOKIE_SECURE is True; "
                "assert Config.SESSION_COOKIE_HTTPONLY is True; "
                "assert Config.SESSION_COOKIE_SAMESITE == 'Lax'"
            ),
        ],
        env=clean_env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert probe.returncode == 0, probe.stderr

    normalized = _normalize_db_url("postgres://user:pass@host:5432/mydb")
    assert normalized.startswith(("postgresql://", "postgresql+psycopg://"))


def test_csrf_origin_headers_and_rate_limiting(tmp_path):
    reset_rate_limits()
    db_file = tmp_path / "sec_test.db"

    class SecConfig(Config):
        TESTING = True
        ENV_NAME = "testing"
        SECRET_KEY = "sec-pytest-key"
        SESSION_COOKIE_SECURE = False
        RATELIMIT_ENABLED = True
        AUTH_LOGIN_LIMIT = 3
        AUTH_REGISTER_LIMIT = 5
        AUTH_WINDOW_SECONDS = 60
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{db_file.as_posix()}"

    sec_app = create_app(SecConfig)
    client = sec_app.test_client()

    reg = _register(client, "rateuser", "rate@example.com")
    assert reg.status_code == 201
    hdr = _auth_headers(reg)
    assert reg.headers["X-Content-Type-Options"] == "nosniff"
    assert reg.headers["X-Frame-Options"] == "DENY"
    assert reg.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"

    # Missing / wrong CSRF blocked with 403 across mutations
    assert client.post("/api/transactions", json={"tx_type": "expense", "amount": "10"}).status_code == 403
    assert client.post("/api/budgets", json={"month": "2026-12", "limit": "500"}, headers={"X-CSRF-Token": "bad"}).status_code == 403
    assert client.post("/api/categories", json={"name": "Pets", "kind": "expense"}).status_code == 403
    assert client.post("/api/transactions", json={"tx_type": "expense", "amount": "10"}, headers=hdr).status_code == 201

    # Cross-origin and opaque Origin blocked on public JSON login
    for bad_origin in ("https://evil.example", "null"):
        r_origin = client.post(
            "/api/auth/login",
            json={"identifier": "rateuser", "password": "wrong"},
            headers={"Origin": bad_origin},
        )
        assert r_origin.status_code == 403

    # Rate limit triggers 429 on 4th login attempt
    for _ in range(3):
        assert client.post("/api/auth/login", json={"identifier": "rateuser", "password": "wrong"}).status_code == 401
    blocked = client.post("/api/auth/login", json={"identifier": "rateuser", "password": "wrong"})
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers
    reset_rate_limits()


def test_cross_user_ownership_enforced_403(app):
    alice, bob = app.test_client(), app.test_client()
    ra = _register(alice, "alice", "alice@example.com")
    rb = _register(bob, "bob", "bob@example.com")
    ha, hb = _auth_headers(ra), _auth_headers(rb)

    food_id = _get_category_id(alice, "Food", "expense")
    tx_id = alice.post(
        "/api/transactions",
        json={"tx_type": "expense", "amount": "249.50", "category_id": food_id, "tx_date": "2026-12-18", "note": "Lunch"},
        headers=ha,
    ).get_json()["id"]
    b_id = alice.post(
        "/api/budgets",
        json={"month": "2026-12", "category_id": food_id, "limit": "500.00"},
        headers=ha,
    ).get_json()["id"]

    # Bob blocked across transactions, categories, and budgets
    assert bob.get(f"/api/transactions/{tx_id}").status_code == 403
    assert bob.put(f"/api/transactions/{tx_id}", json={"note": "tampered"}, headers=hb).status_code == 403
    assert bob.patch(f"/api/transactions/{tx_id}", json={"amount": "1.00"}, headers=hb).status_code == 403
    assert bob.delete(f"/api/transactions/{tx_id}", headers=hb).status_code == 403
    assert bob.post("/api/transactions", json={"tx_type": "expense", "amount": "10.00", "category_id": food_id}, headers=hb).status_code == 403
    assert bob.delete(f"/api/categories/{food_id}", headers=hb).status_code == 403
    assert bob.put(f"/api/budgets/{b_id}", json={"limit": "1.00"}, headers=hb).status_code == 403
    assert bob.delete(f"/api/budgets/{b_id}", headers=hb).status_code == 403
    assert bob.post("/api/budgets", json={"month": "2026-12", "category_id": food_id, "limit": "50.00"}, headers=hb).status_code == 403

    # Bob's reads remain isolated
    ov_bob = bob.get("/api/analytics/overview?month=2026-12&months=6").get_json()
    assert ov_bob["summary"]["income"] == "0.00"
    assert ov_bob["summary"]["expense"] == "0.00"
    assert bob.get("/api/budgets?month=2026-12").get_json()["items"] == []
    assert list(csv.DictReader(io.StringIO(bob.get("/api/transactions/export?month=2026-12").data.decode("utf-8")))) == []


def test_input_validation_and_integer_paise_precision(app):
    client = app.test_client()
    hdr = _auth_headers(_register(client, "alice", "alice@example.com"))
    food_id = _get_category_id(client, "Food", "expense")

    assert client.post("/api/transactions", json={"tx_type": "expense", "amount": "0.10", "tx_date": "2026-12-01"}, headers=hdr).status_code == 201
    assert client.post("/api/transactions", json={"tx_type": "expense", "amount": "0.20", "tx_date": "2026-12-02"}, headers=hdr).status_code == 201
    summary = client.get("/api/summary?month=2026-12").get_json()
    assert summary["expense_paise"] == 30
    assert summary["expense"] == "0.30"

    bad_payloads = [
        {"tx_type": "expense", "amount": "-5"},
        {"tx_type": "expense", "amount": "0"},
        {"tx_type": "expense", "amount": "1.234"},
        {"tx_type": "invalid", "amount": "10"},
        {"tx_type": "expense", "amount": "10", "tx_date": "2026-02-30"},
        {"tx_type": "income", "amount": "10", "category_id": food_id},
    ]
    for payload in bad_payloads:
        assert client.post("/api/transactions", json=payload, headers=hdr).status_code == 400

    assert client.get("/api/analytics/monthly-trend?months=99").status_code == 400
    assert client.get("/api/summary?month=2026-13").status_code == 400
    assert client.get("/api/transactions?start_date=2026-12-20&end_date=2026-12-10").status_code == 400
    assert client.get(f"/api/transactions?search={'a' * 101}").status_code == 400


def test_categories_duplicate_and_delete_cascade(app):
    client = app.test_client()
    hdr = _auth_headers(_register(client, "alice", "alice@example.com"))

    cat_res = client.post("/api/categories", json={"name": "Hobbies", "kind": "expense"}, headers=hdr)
    assert cat_res.status_code == 201
    cat_id = cat_res.get_json()["id"]

    # Case-insensitive duplicate rejected (409), invalid kind rejected (400)
    assert client.post("/api/categories", json={"name": "hobbies", "kind": "expense"}, headers=hdr).status_code == 409
    assert client.post("/api/categories", json={"name": "Other", "kind": "transfer"}, headers=hdr).status_code == 400

    tx_id = client.post(
        "/api/transactions",
        json={"tx_type": "expense", "amount": "150.00", "category_id": cat_id, "tx_date": "2026-12-10", "note": "Sketchbook"},
        headers=hdr,
    ).get_json()["id"]
    assert client.post("/api/budgets", json={"month": "2026-12", "limit": "1000.00"}, headers=hdr).status_code == 201
    assert client.post("/api/budgets", json={"month": "2026-12", "category_id": cat_id, "limit": "300.00"}, headers=hdr).status_code == 201

    assert client.delete(f"/api/categories/{cat_id}", headers=hdr).status_code == 200
    fetched = client.get(f"/api/transactions/{tx_id}").get_json()
    assert fetched["category_id"] is None
    assert fetched["category_name"] == "Uncategorized"

    # Category budget cascaded; overall monthly budget stayed intact
    remaining_budgets = client.get("/api/budgets?month=2026-12").get_json()["items"]
    assert len(remaining_budgets) == 1
    assert remaining_budgets[0]["is_overall"] is True

    assert client.delete(f"/api/transactions/{tx_id}", headers=hdr).status_code == 200
    assert client.get(f"/api/transactions/{tx_id}").status_code == 404


def test_budgets_crud_thresholds_and_validation(app):
    client = app.test_client()
    hdr = _auth_headers(_register(client, "alice", "alice@example.com"))
    food_id = _get_category_id(client, "Food", "expense")
    salary_id = _get_category_id(client, "Salary", "income")

    assert client.post("/api/budgets", json={"month": "2026-12", "category_id": salary_id, "limit": "500"}, headers=hdr).status_code == 400
    assert client.post("/api/budgets", json={"month": "2026-12", "limit": "1000.00"}, headers=hdr).status_code == 201
    assert client.post("/api/budgets", json={"month": "2026-12", "limit": "2000.00"}, headers=hdr).status_code == 409

    b_food = client.post("/api/budgets", json={"month": "2026-12", "category_id": food_id, "limit": "500.00"}, headers=hdr)
    assert b_food.status_code == 201
    assert client.post("/api/budgets", json={"month": "2026-12", "category_id": food_id, "limit": "600.00"}, headers=hdr).status_code == 409
    b_food_id = b_food.get_json()["id"]

    # Spend 550 on Food + 250 uncategorized = 800 overall
    client.post("/api/transactions", json={"tx_type": "expense", "amount": "550.00", "category_id": food_id, "tx_date": "2026-12-05"}, headers=hdr)
    client.post("/api/transactions", json={"tx_type": "expense", "amount": "250.00", "tx_date": "2026-12-06"}, headers=hdr)

    res = client.get("/api/budgets?month=2026-12").get_json()
    assert res["warning_count"] == 1 and res["exceeded_count"] == 1
    by_name = {x["category_name"]: x for x in res["items"]}
    assert by_name["Overall Monthly Budget"]["status"] == "warning"
    assert by_name["Overall Monthly Budget"]["percent_used"] == 80.0
    assert by_name["Food"]["status"] == "exceeded"
    assert by_name["Food"]["remaining"] == "-50.00"

    # Raising Food limit to 1000 moves status back to ok
    updated = client.put(f"/api/budgets/{b_food_id}", json={"limit": "1000.00"}, headers=hdr).get_json()
    assert updated["status"] == "ok"
    assert updated["remaining"] == "450.00"

    assert client.delete(f"/api/budgets/{b_food_id}", headers=hdr).status_code == 200


def test_filters_escaped_search_date_range_and_pagination(app):
    client = app.test_client()
    hdr = _auth_headers(_register(client, "alice", "alice@example.com"))

    entries = [
        ("2026-11-28", "100.00", "100% cashback"),
        ("2026-11-29", "100.00", "100 rupees"),
        ("2026-12-01", "100.00", "order_42"),
        ("2026-12-02", "100.00", "orderX42"),
        ("2026-12-03", "100.00", r"path\item"),
    ]
    for tx_date, amt, note in entries:
        assert client.post(
            "/api/transactions",
            json={"tx_type": "expense", "amount": amt, "tx_date": tx_date, "note": note},
            headers=hdr,
        ).status_code == 201

    assert [x["note"] for x in client.get("/api/transactions?search=100%25").get_json()["items"]] == ["100% cashback"]
    assert [x["note"] for x in client.get("/api/transactions?search=order_42").get_json()["items"]] == ["order_42"]
    assert [x["note"] for x in client.get("/api/transactions?search=path%5Citem").get_json()["items"]] == [r"path\item"]

    # Cross-month date range
    dr = client.get("/api/transactions?start_date=2026-11-29&end_date=2026-12-02").get_json()
    assert dr["total"] == 3

    # Pagination without overlap
    p1 = client.get("/api/transactions?limit=2&offset=0").get_json()
    p2 = client.get("/api/transactions?limit=2&offset=2").get_json()
    p3 = client.get("/api/transactions?limit=2&offset=4").get_json()
    assert p1["total"] == 5 and len(p1["items"]) == 2
    assert len(p2["items"]) == 2 and len(p3["items"]) == 1
    ids = [x["id"] for x in (*p1["items"], *p2["items"], *p3["items"])]
    assert len(set(ids)) == 5


def test_csv_export_headers_and_formula_neutralization(app):
    client = app.test_client()
    hdr = _auth_headers(_register(client, "alice", "alice@example.com"))

    for note in ("=SUM(A1:A2)", "  +cmd|' /C calc'!A0", "normal lunch"):
        client.post(
            "/api/transactions",
            json={"tx_type": "expense", "amount": "12.50", "tx_date": "2026-12-10", "note": note},
            headers=hdr,
        )

    res = client.get("/api/transactions/export?month=2026-12")
    assert res.status_code == 200
    assert "text/csv" in res.headers["Content-Type"]
    assert res.headers["Cache-Control"] == "no-store"
    assert res.headers["X-Content-Type-Options"] == "nosniff"
    assert 'filename="expenses_2026-12.csv"' in res.headers["Content-Disposition"]

    rows = list(csv.DictReader(io.StringIO(res.data.decode("utf-8"))))
    notes = {r["Note"] for r in rows}
    assert notes == {"'=SUM(A1:A2)", "'+cmd|' /C calc'!A0", "normal lunch"}
    assert _csv_safe_cell("  +cmd|' /C calc'!A0") == "'  +cmd|' /C calc'!A0"


def test_static_js_modules_and_dashboard_html(app):
    client = app.test_client()
    _register(client, "alice", "alice@example.com")

    html = client.get("/").data.decode("utf-8")
    for marker in (
        'name="csrf-token"',
        'type="module"',
        "budgetList",
        "filterStartDate",
        "filterEndDate",
        "pageSizeSelect",
        "btnExportCsv",
    ):
        assert marker in html
    assert html.count("chart.umd.min.js") == 1
    assert html.index("chart.umd.min.js") < html.index("js/dashboard.js")

    for mod in ("utils.js", "api.js", "charts.js", "budgets.js", "transactions.js", "dashboard.js"):
        r = client.get(f"/static/js/{mod}")
        assert r.status_code == 200
        assert "javascript" in r.headers.get("Content-Type", "").lower()

    css_r = client.get("/static/css/dashboard.css")
    assert css_r.status_code == 200
    assert "css" in css_r.headers.get("Content-Type", "").lower()
