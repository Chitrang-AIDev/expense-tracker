from __future__ import annotations

from flask import Blueprint, abort, jsonify, request
from flask_login import current_user, login_required
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from app import db
from app.models import Budget, Category
from app.services.budgets import get_budget_progress_item, get_budgets_with_progress
from app.services.summary import month_bounds, parse_amount_to_paise

budgets_bp = Blueprint("budgets", __name__)


def _get_owned_budget(budget_id: int) -> Budget:
    budget = db.session.get(Budget, budget_id)
    if budget is None:
        abort(404, description="Budget not found.")
    if budget.user_id != current_user.id:
        abort(403, description="You do not have permission to access this budget.")
    return budget


def _resolve_budget_category(raw_cat_id) -> int | None:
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
    if cat.kind != "expense":
        raise ValueError(f"Budgets only apply to expense categories, not '{cat.name}' ({cat.kind}).")
    return cat.id


@budgets_bp.route("/api/budgets", methods=["GET"])
@login_required
def list_budgets():
    month = request.args.get("month")
    try:
        data = get_budgets_with_progress(current_user.id, month)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400
    return jsonify(data), 200


@budgets_bp.route("/api/budgets", methods=["POST"])
@login_required
def create_budget():
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON body."}), 400

    try:
        month_label, _, _ = month_bounds(data.get("month"))
        limit_paise = parse_amount_to_paise(data.get("limit"))
        category_id = _resolve_budget_category(data.get("category_id"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    existing_stmt = select(Budget).where(
        Budget.user_id == current_user.id,
        Budget.month == month_label,
        Budget.category_id.is_(None) if category_id is None else Budget.category_id == category_id,
    )
    if db.session.scalar(existing_stmt) is not None:
        return jsonify({"error": "A budget already exists for this month and category."}), 409

    budget = Budget(
        user_id=current_user.id,
        category_id=category_id,
        month=month_label,
        limit_paise=limit_paise,
    )
    try:
        db.session.add(budget)
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return jsonify({"error": "A budget already exists for this month and category."}), 409

    return jsonify(get_budget_progress_item(budget)), 201


@budgets_bp.route("/api/budgets/<int:budget_id>", methods=["PUT", "PATCH"])
@login_required
def update_budget(budget_id: int):
    budget = _get_owned_budget(budget_id)
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify({"error": "Invalid JSON body."}), 400

    if "limit" not in data:
        return jsonify({"error": "limit is required."}), 400

    try:
        budget.limit_paise = parse_amount_to_paise(data.get("limit"))
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    db.session.commit()
    return jsonify(get_budget_progress_item(budget)), 200


@budgets_bp.route("/api/budgets/<int:budget_id>", methods=["DELETE"])
@login_required
def delete_budget(budget_id: int):
    budget = _get_owned_budget(budget_id)
    db.session.delete(budget)
    db.session.commit()
    return jsonify({"deleted_id": budget_id}), 200
