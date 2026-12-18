from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from sqlalchemy import func, select
from sqlalchemy.orm import joinedload
from app import db
from app.models import Budget, Transaction
from app.services.summary import month_bounds, paise_to_amount_str, paise_to_float


def _compute_status(spent_paise: int, limit_paise: int) -> tuple[float, float, str]:
    pct_dec = (Decimal(spent_paise) * Decimal(100) / Decimal(limit_paise)).quantize(
        Decimal("0.1"), rounding=ROUND_HALF_UP
    )
    percent_used = float(pct_dec)
    progress_pct = min(100.0, percent_used)
    if spent_paise > limit_paise:
        status = "exceeded"
    elif spent_paise * 100 >= limit_paise * 80:
        status = "warning"
    else:
        status = "ok"
    return percent_used, progress_pct, status


def _serialize_budget(budget: Budget, spent_paise: int) -> dict:
    remaining_paise = budget.limit_paise - spent_paise
    percent_used, progress_pct, status = _compute_status(spent_paise, budget.limit_paise)
    is_overall = budget.category_id is None
    return {
        "id": budget.id,
        "month": budget.month,
        "category_id": budget.category_id,
        "category_name": "Overall Monthly Budget" if is_overall else (
            budget.category.name if budget.category else "Deleted Category"
        ),
        "is_overall": is_overall,
        "limit_paise": budget.limit_paise,
        "limit": paise_to_amount_str(budget.limit_paise),
        "limit_num": paise_to_float(budget.limit_paise),
        "spent_paise": spent_paise,
        "spent": paise_to_amount_str(spent_paise),
        "spent_num": paise_to_float(spent_paise),
        "remaining_paise": remaining_paise,
        "remaining": paise_to_amount_str(remaining_paise),
        "remaining_num": paise_to_float(remaining_paise),
        "percent_used": percent_used,
        "progress_pct": progress_pct,
        "status": status,
    }


def _spent_map_for_month(user_id: int, month_str: str) -> tuple[int, dict[int | None, int]]:
    _, start, end = month_bounds(month_str)
    rows = db.session.execute(
        select(
            Transaction.category_id,
            func.coalesce(func.sum(Transaction.amount_paise), 0).label("total_paise"),
        )
        .where(
            Transaction.user_id == user_id,
            Transaction.tx_type == "expense",
            Transaction.tx_date >= start,
            Transaction.tx_date < end,
        )
        .group_by(Transaction.category_id)
    ).all()

    spent_by_cat: dict[int | None, int] = {}
    overall_spent = 0
    for cat_id, total_paise in rows:
        total_int = int(total_paise or 0)
        spent_by_cat[cat_id] = total_int
        overall_spent += total_int
    return overall_spent, spent_by_cat


def get_budget_progress_item(budget: Budget) -> dict:
    overall_spent, spent_by_cat = _spent_map_for_month(budget.user_id, budget.month)
    spent = overall_spent if budget.category_id is None else spent_by_cat.get(budget.category_id, 0)
    return _serialize_budget(budget, spent)


def get_budgets_with_progress(user_id: int, month_str: str | None = None) -> dict:
    label, _, _ = month_bounds(month_str)
    overall_spent, spent_by_cat = _spent_map_for_month(user_id, label)

    stmt = (
        select(Budget)
        .options(joinedload(Budget.category))
        .where(Budget.user_id == user_id, Budget.month == label)
    )
    budgets = db.session.scalars(stmt).all()
    items = [
        _serialize_budget(
            b,
            overall_spent if b.category_id is None else spent_by_cat.get(b.category_id, 0),
        )
        for b in budgets
    ]
    items.sort(key=lambda x: (0 if x["is_overall"] else 1, x["category_name"].lower()))

    return {
        "month": label,
        "items": items,
        "overall_spent_paise": overall_spent,
        "overall_spent": paise_to_amount_str(overall_spent),
        "exceeded_count": sum(1 for x in items if x["status"] == "exceeded"),
        "warning_count": sum(1 for x in items if x["status"] == "warning"),
    }
