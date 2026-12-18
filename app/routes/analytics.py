from __future__ import annotations

from flask import Blueprint, jsonify, request
from flask_login import current_user, login_required
from app.services.summary import get_monthly_summary, get_monthly_trend

analytics_bp = Blueprint("analytics", __name__)


def _parse_months_param(default: int = 6) -> int:
    raw = request.args.get("months", str(default)).strip()
    try:
        months = int(raw)
    except ValueError as exc:
        raise ValueError("months must be an integer between 1 and 24.") from exc
    if not (1 <= months <= 24):
        raise ValueError("months must be an integer between 1 and 24.")
    return months


@analytics_bp.route("/api/analytics/overview", methods=["GET"])
@login_required
def overview():
    month = request.args.get("month")
    try:
        months = _parse_months_param(default=6)
        summary = get_monthly_summary(current_user.id, month)
        trend = get_monthly_trend(current_user.id, months=months, end_month_str=summary["month"])
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    return jsonify({
        "month": summary["month"],
        "summary": summary,
        "trend": trend,
    }), 200


@analytics_bp.route("/api/analytics/category-breakdown", methods=["GET"])
@login_required
def category_breakdown():
    month = request.args.get("month")
    try:
        summary = get_monthly_summary(current_user.id, month)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    return jsonify({
        "month": summary["month"],
        "items": summary["expense_by_category"],
    }), 200


@analytics_bp.route("/api/analytics/monthly-trend", methods=["GET"])
@login_required
def monthly_trend():
    month = request.args.get("month")
    try:
        months = _parse_months_param(default=6)
        trend = get_monthly_trend(current_user.id, months=months, end_month_str=month)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    return jsonify({
        "end_month": trend[-1]["month"] if trend else month,
        "months": months,
        "items": trend,
    }), 200
