from __future__ import annotations

import csv
import io
import re
from datetime import date
from flask import Blueprint, Response, abort, jsonify, render_template, request
from flask_login import current_user, login_required
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload
from app import db
from app.models import Category, Transaction
from app.services.summary import (
    VALID_TX_TYPES,
    get_monthly_summary,
    month_bounds,
    paise_to_amount_str,
    parse_amount_to_paise,
    parse_iso_date,
)

transactions_bp = Blueprint("transactions", __name__)

MAX_SEARCH_LEN = 100
MAX_EXPORT_ROWS = 10_000
CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
MONTH_FILENAME_RE = re.compile(r"^\d{4}-\d{2}$")


def _serialize_category(cat: Category) -> dict:
    return {"id": cat.id, "name": cat.name, "kind": cat.kind}


def _serialize_tx(tx: Transaction) -> dict:
    return {
        "id": tx.id,
        "tx_type": tx.tx_type,
        "amount": paise_to_amount_str(tx.amount_paise),
        "amount_paise": tx.amount_paise,
        "tx_date": tx.tx_date.isoformat(),
        "note": tx.note or "",
        "category_id": tx.category_id,
        "category_name": tx.category.name if tx.category else "Uncategorized",
        "created_at": tx.created_at.isoformat(),
    }


def _get_owned_transaction(tx_id: int) -> Transaction:
    tx = db.session.get(Transaction, tx_id)
    if tx is None:
        abort(404, description="Transaction not found.")
    if tx.user_id != current_user.id:
        abort(403, description="You do not have permission to access this transaction.")
    return tx


def _resolve_owned_category(raw_cat_id, tx_type: str) -> int | None:
    if raw_cat_id in (None, ""):
        return None
    if isinstance(raw_cat_id, bool):
        raise ValueError("Invalid category_id.")
    try:
        cat_id = int(raw_cat_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("category_id must be an integer.") from exc
    if cat_id <= 0:
        raise ValueError("category_id must be positive.")

    cat = db.session.get(Category, cat_id)
    if cat is None:
        raise ValueError("Category not found.")
    if cat.user_id != current_user.id:
        abort(403, description="You do not have permission to use this category.")
    if cat.kind != tx_type:
        raise ValueError(f"Category '{cat.name}' is for {cat.kind}, not {tx_type}.")
    return cat.id


def _clean_note(raw_note) -> str:
    if raw_note is None:
        return ""
    if not isinstance(raw_note, str):
        raise ValueError("Note must be a string.")
    note = raw_note.strip()
    if len(note) > 255:
        raise ValueError("Note must be 255 characters or fewer.")
    return note


def _resolve_tx_date(raw_date, *, allow_default: bool) -> date:
    if raw_date is None or raw_date == "":
        if allow_default:
            return date.today()
        raise ValueError("tx_date must be a valid YYYY-MM-DD date.")
    if not isinstance(raw_date, str):
        raise ValueError("tx_date must be a YYYY-MM-DD string.")
    return parse_iso_date(raw_date)


def _escape_like(term: str) -> str:
    return term.replace("\\", "\\\\").replace("%", r"\%").replace("_", r"\_")


def _csv_safe_cell(value: str | None) -> str:
    text = "" if value is None else str(value)
    if text and (text[0] in CSV_FORMULA_PREFIXES or text.lstrip(" \t\r\n")[:1] in CSV_FORMULA_PREFIXES):
        return f"'{text}"
    return text


def _build_transaction_filters(user_id: int, args) -> list:
    filters = [Transaction.user_id == user_id]

    tx_type = args.get("tx_type", "").strip().lower()
    if tx_type:
        if tx_type not in VALID_TX_TYPES:
            raise ValueError("tx_type must be 'income' or 'expense'.")
        filters.append(Transaction.tx_type == tx_type)

    raw_cat_id = args.get("category_id", "").strip()
    if raw_cat_id:
        try:
            cat_id = int(raw_cat_id)
            if cat_id <= 0:
                raise ValueError()
        except ValueError as exc:
            raise ValueError("category_id must be a positive integer.") from exc
        filters.append(Transaction.category_id == cat_id)

    month = args.get("month", "").strip()
    if month:
        _, start, end = month_bounds(month)
        filters.append(Transaction.tx_date >= start)
        filters.append(Transaction.tx_date < end)

    raw_start = args.get("start_date", "").strip()
    raw_end = args.get("end_date", "").strip()
    parsed_start = parse_iso_date(raw_start) if raw_start else None
    parsed_end = parse_iso_date(raw_end) if raw_end else None
    if parsed_start:
        filters.append(Transaction.tx_date >= parsed_start)
    if parsed_end:
        filters.append(Transaction.tx_date <= parsed_end)
    if parsed_start and parsed_end and parsed_start > parsed_end:
        raise ValueError("start_date cannot be after end_date.")

    search = args.get("search", "").strip()
    if search:
        if len(search) > MAX_SEARCH_LEN:
            raise ValueError(f"search must be {MAX_SEARCH_LEN} characters or fewer.")
        filters.append(Transaction.note.ilike(f"%{_escape_like(search)}%", escape="\\"))

    return filters


@transactions_bp.route("/api/health", methods=["GET"])
def api_health():
    return jsonify({"status": "ok", "app": "expense-tracker"}), 200


@transactions_bp.route("/", methods=["GET"])
@login_required
def index():
    return render_template("dashboard.html", current_month=date.today().strftime("%Y-%m"))


# --- Categories API ---

@transactions_bp.route("/api/categories", methods=["GET"])
@login_required
def list_categories():
    stmt = select(Category).where(Category.user_id == current_user.id)
    kind = request.args.get("kind", "").strip().lower()
    if kind:
        if kind not in VALID_TX_TYPES:
            return jsonify({"error": "kind must be 'income' or 'expense'."}), 400
        stmt = stmt.where(Category.kind == kind)

    stmt = stmt.order_by(Category.kind.asc(), Category.name.asc())
    items = db.session.scalars(stmt).all()
    return jsonify({"items": [_serialize_category(c) for c in items]}), 200


@transactions_bp.route("/api/categories", methods=["POST"])
@login_required
def create_category():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON body."}), 400

    raw_name = data.get("name")
    raw_kind = data.get("kind", "expense")
    if not isinstance(raw_name, str):
        return jsonify({"error": "Category name must be a string."}), 400
    if not isinstance(raw_kind, str):
        return jsonify({"error": "Category kind must be a string."}), 400

    name = raw_name.strip()
    kind = raw_kind.strip().lower()

    if not name or len(name) > 50:
        return jsonify({"error": "Category name must be between 1 and 50 characters."}), 400
    if kind not in VALID_TX_TYPES:
        return jsonify({"error": "Category kind must be 'income' or 'expense'."}), 400

    dup = db.session.scalar(
        select(Category).where(
            Category.user_id == current_user.id,
            func.lower(Category.name) == name.lower(),
        )
    )
    if dup is not None:
        return jsonify({"error": "A category with that name already exists."}), 409

    cat = Category(user_id=current_user.id, name=name, kind=kind)
    try:
        db.session.add(cat)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({"error": "A category with that name already exists."}), 409

    return jsonify(_serialize_category(cat)), 201


@transactions_bp.route("/api/categories/<int:cat_id>", methods=["DELETE"])
@login_required
def delete_category(cat_id: int):
    cat = db.session.get(Category, cat_id)
    if cat is None:
        abort(404, description="Category not found.")
    if cat.user_id != current_user.id:
        abort(403, description="You do not have permission to delete this category.")

    db.session.execute(
        update(Transaction)
        .where(Transaction.user_id == current_user.id, Transaction.category_id == cat.id)
        .values(category_id=None)
    )
    db.session.delete(cat)
    db.session.commit()
    return jsonify({"deleted_id": cat_id}), 200


# --- Transactions API ---

@transactions_bp.route("/api/transactions/export", methods=["GET"])
@login_required
def export_transactions_csv():
    try:
        filters = _build_transaction_filters(current_user.id, request.args)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    stmt = (
        select(Transaction)
        .options(joinedload(Transaction.category))
        .where(*filters)
        .order_by(Transaction.tx_date.desc(), Transaction.id.desc())
        .limit(MAX_EXPORT_ROWS + 1)
    )
    rows = db.session.scalars(stmt).all()
    truncated = len(rows) > MAX_EXPORT_ROWS
    items = rows[:MAX_EXPORT_ROWS]

    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["Date", "Category", "Type", "Amount (INR)", "Note"])
    for tx in items:
        cat_name = tx.category.name if tx.category else "Uncategorized"
        writer.writerow([
            tx.tx_date.isoformat(),
            _csv_safe_cell(cat_name),
            tx.tx_type,
            paise_to_amount_str(tx.amount_paise),
            _csv_safe_cell(tx.note),
        ])

    month_label = request.args.get("month", "").strip()
    raw_start = request.args.get("start_date", "").strip()
    raw_end = request.args.get("end_date", "").strip()
    if raw_start or raw_end:
        s_part = parse_iso_date(raw_start).isoformat() if raw_start else "start"
        e_part = parse_iso_date(raw_end).isoformat() if raw_end else "end"
        filename = f"expenses_{s_part}_to_{e_part}.csv"
    elif MONTH_FILENAME_RE.match(month_label):
        filename = f"expenses_{month_label}.csv"
    else:
        filename = "expenses_export.csv"

    return Response(
        buf.getvalue(),
        status=200,
        headers={
            "Content-Type": "text/csv; charset=utf-8",
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Export-Truncated": "true" if truncated else "false",
        },
    )


@transactions_bp.route("/api/transactions", methods=["GET"])
@login_required
def list_transactions():
    try:
        filters = _build_transaction_filters(current_user.id, request.args)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    try:
        limit = int(request.args.get("limit", "100"))
        offset = int(request.args.get("offset", "0"))
    except ValueError:
        return jsonify({"error": "limit and offset must be integers."}), 400
    limit = max(1, min(limit, 500))
    offset = max(0, offset)

    total = int(db.session.scalar(select(func.count(Transaction.id)).where(*filters)) or 0)
    stmt = (
        select(Transaction)
        .options(joinedload(Transaction.category))
        .where(*filters)
        .order_by(Transaction.tx_date.desc(), Transaction.id.desc())
        .limit(limit)
        .offset(offset)
    )
    items = db.session.scalars(stmt).all()
    return jsonify({
        "items": [_serialize_tx(tx) for tx in items],
        "total": total,
        "limit": limit,
        "offset": offset,
    }), 200


@transactions_bp.route("/api/transactions", methods=["POST"])
@login_required
def create_transaction():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON body."}), 400

    raw_type = data.get("tx_type")
    if not isinstance(raw_type, str):
        return jsonify({"error": "tx_type must be 'income' or 'expense'."}), 400
    tx_type = raw_type.strip().lower()
    if tx_type not in VALID_TX_TYPES:
        return jsonify({"error": "tx_type must be 'income' or 'expense'."}), 400

    try:
        amount_paise = parse_amount_to_paise(data.get("amount"))
        tx_date = _resolve_tx_date(data.get("tx_date"), allow_default=True)
        category_id = _resolve_owned_category(data.get("category_id"), tx_type)
        note = _clean_note(data.get("note"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    tx = Transaction(
        user_id=current_user.id,
        category_id=category_id,
        tx_type=tx_type,
        amount_paise=amount_paise,
        tx_date=tx_date,
        note=note,
    )
    db.session.add(tx)
    db.session.commit()
    return jsonify(_serialize_tx(tx)), 201


@transactions_bp.route("/api/transactions/<int:tx_id>", methods=["GET"])
@login_required
def get_transaction(tx_id: int):
    tx = _get_owned_transaction(tx_id)
    return jsonify(_serialize_tx(tx)), 200


@transactions_bp.route("/api/transactions/<int:tx_id>", methods=["PUT", "PATCH"])
@login_required
def update_transaction(tx_id: int):
    tx = _get_owned_transaction(tx_id)
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON body."}), 400

    new_type = tx.tx_type
    if "tx_type" in data:
        raw_type = data.get("tx_type")
        if not isinstance(raw_type, str):
            return jsonify({"error": "tx_type must be 'income' or 'expense'."}), 400
        candidate = raw_type.strip().lower()
        if candidate not in VALID_TX_TYPES:
            return jsonify({"error": "tx_type must be 'income' or 'expense'."}), 400
        new_type = candidate

    try:
        if "amount" in data:
            tx.amount_paise = parse_amount_to_paise(data.get("amount"))
        if "tx_date" in data:
            tx.tx_date = _resolve_tx_date(data.get("tx_date"), allow_default=False)
        if "note" in data:
            tx.note = _clean_note(data.get("note"))
        if "category_id" in data:
            tx.category_id = _resolve_owned_category(data.get("category_id"), new_type)
        elif new_type != tx.tx_type and tx.category is not None and tx.category.kind != new_type:
            return jsonify({
                "error": "Existing category does not match new tx_type; specify a matching category_id or null."
            }), 400
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    tx.tx_type = new_type
    db.session.commit()
    return jsonify(_serialize_tx(tx)), 200


@transactions_bp.route("/api/transactions/<int:tx_id>", methods=["DELETE"])
@login_required
def delete_transaction(tx_id: int):
    tx = _get_owned_transaction(tx_id)
    db.session.delete(tx)
    db.session.commit()
    return jsonify({"deleted_id": tx_id}), 200


# --- Monthly Summary API ---

@transactions_bp.route("/api/summary", methods=["GET"])
@login_required
def monthly_summary():
    month = request.args.get("month")
    try:
        summary = get_monthly_summary(current_user.id, month)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify(summary), 200
