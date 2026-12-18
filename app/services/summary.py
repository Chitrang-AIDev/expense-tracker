from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from sqlalchemy import case, func, select
from app import db
from app.models import Category, Transaction

VALID_TX_TYPES = {"income", "expense"}
MAX_AMOUNT_RUPEES = Decimal("1000000000")
AMOUNT_STR_RE = re.compile(r"^(?:\d+(?:\.\d{1,2})?|\.\d{1,2})$", re.ASCII)
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$", re.ASCII)
MONTH_RE = re.compile(r"^\d{4}-\d{2}$", re.ASCII)


def parse_amount_to_paise(raw_value) -> int:
    if raw_value is None or isinstance(raw_value, bool):
        raise ValueError("Amount is required.")
    if not isinstance(raw_value, (str, int, float, Decimal)):
        raise ValueError("Amount must be a valid number.")

    if isinstance(raw_value, int):
        dec = Decimal(raw_value)
    elif isinstance(raw_value, Decimal):
        dec = raw_value
    else:
        text = str(raw_value).strip()
        if not text:
            raise ValueError("Amount is required.")
        if not AMOUNT_STR_RE.match(text):
            raise ValueError("Amount must be a positive number with at most 2 decimal places.")
        try:
            dec = Decimal(text)
        except InvalidOperation as exc:
            raise ValueError("Amount must be a valid number.") from exc

    if not dec.is_finite():
        raise ValueError("Amount must be a finite number.")
    if dec <= 0:
        raise ValueError("Amount must be greater than zero.")
    if dec > MAX_AMOUNT_RUPEES:
        raise ValueError("Amount exceeds the maximum allowed limit.")

    quantized = dec.quantize(Decimal("0.01"))
    if dec != quantized:
        raise ValueError("Amount can have at most 2 decimal places.")

    paise = int(quantized * 100)
    if paise <= 0:
        raise ValueError("Amount must be greater than zero.")
    return paise


def parse_iso_date(raw_value: str | None) -> date:
    if not isinstance(raw_value, str):
        raise ValueError("Date must be in YYYY-MM-DD format.")
    text = raw_value.strip()
    if not ISO_DATE_RE.match(text):
        raise ValueError("Date must be in YYYY-MM-DD format.")
    try:
        parsed = date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError("Date must be a valid calendar date (YYYY-MM-DD).") from exc
    if not (1900 <= parsed.year <= 2100):
        raise ValueError("Date year must be between 1900 and 2100.")
    return parsed


def month_bounds(month_str: str | None = None) -> tuple[str, date, date]:
    if month_str is None:
        today = date.today()
        year, month = today.year, today.month
    elif not isinstance(month_str, str):
        raise ValueError("Month must be in YYYY-MM format.")
    else:
        text = month_str.strip()
        if not text:
            today = date.today()
            year, month = today.year, today.month
        else:
            if not MONTH_RE.match(text):
                raise ValueError("Month must be in YYYY-MM format.")
            year, month = int(text[:4]), int(text[5:])
            if not (1900 <= year <= 2100) or not (1 <= month <= 12):
                raise ValueError("Month must be a valid YYYY-MM value.")

    start = date(year, month, 1)
    end = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    return f"{year:04d}-{month:02d}", start, end


def paise_to_amount_str(paise: int | None) -> str:
    return f"{Decimal(paise or 0) / Decimal(100):.2f}"


def paise_to_float(paise: int | None) -> float:
    return float((Decimal(paise or 0) / Decimal(100)).quantize(Decimal("0.01")))


def get_monthly_summary(user_id: int, month_str: str | None = None) -> dict:
    label, start, end = month_bounds(month_str)

    totals_stmt = select(
        func.coalesce(
            func.sum(case((Transaction.tx_type == "income", Transaction.amount_paise), else_=0)),
            0,
        ).label("income_paise"),
        func.coalesce(
            func.sum(case((Transaction.tx_type == "expense", Transaction.amount_paise), else_=0)),
            0,
        ).label("expense_paise"),
        func.count(Transaction.id).label("tx_count"),
    ).where(
        Transaction.user_id == user_id,
        Transaction.tx_date >= start,
        Transaction.tx_date < end,
    )
    row = db.session.execute(totals_stmt).one()
    income_paise = int(row.income_paise or 0)
    expense_paise = int(row.expense_paise or 0)
    balance_paise = income_paise - expense_paise

    breakdown_stmt = (
        select(
            Category.id,
            Category.name,
            func.coalesce(func.sum(Transaction.amount_paise), 0).label("total_paise"),
        )
        .select_from(Transaction)
        .outerjoin(Category, Transaction.category_id == Category.id)
        .where(
            Transaction.user_id == user_id,
            Transaction.tx_type == "expense",
            Transaction.tx_date >= start,
            Transaction.tx_date < end,
        )
        .group_by(Category.id, Category.name)
        .order_by(func.coalesce(func.sum(Transaction.amount_paise), 0).desc())
    )

    expense_by_category = []
    for cat_id, cat_name, total_paise in db.session.execute(breakdown_stmt).all():
        total_int = int(total_paise or 0)
        expense_by_category.append(
            {
                "category_id": cat_id,
                "category_name": cat_name or "Uncategorized",
                "total_paise": total_int,
                "total": paise_to_amount_str(total_int),
                "total_num": paise_to_float(total_int),
            }
        )

    return {
        "month": label,
        "income_paise": income_paise,
        "expense_paise": expense_paise,
        "balance_paise": balance_paise,
        "income": paise_to_amount_str(income_paise),
        "expense": paise_to_amount_str(expense_paise),
        "balance": paise_to_amount_str(balance_paise),
        "transaction_count": int(row.tx_count or 0),
        "expense_by_category": expense_by_category,
    }


def get_monthly_trend(user_id: int, months: int = 6, end_month_str: str | None = None) -> list[dict]:
    months = max(1, min(int(months), 24))
    _, end_start, end_exclusive = month_bounds(end_month_str)

    labels: list[str] = []
    y, m = end_start.year, end_start.month
    for _ in range(months):
        if y < 1:
            break
        labels.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            m = 12
            y -= 1
    labels.reverse()

    first_year, first_month = int(labels[0][:4]), int(labels[0][5:])
    range_start = date(first_year, first_month, 1)

    buckets = {lbl: {"income_paise": 0, "expense_paise": 0} for lbl in labels}

    stmt = select(Transaction.tx_date, Transaction.tx_type, Transaction.amount_paise).where(
        Transaction.user_id == user_id,
        Transaction.tx_date >= range_start,
        Transaction.tx_date < end_exclusive,
    )
    for tx_date, tx_type, amount_paise in db.session.execute(stmt).all():
        key = tx_date.strftime("%Y-%m")
        if key in buckets and tx_type in ("income", "expense"):
            buckets[key][f"{tx_type}_paise"] += int(amount_paise)

    trend = []
    for lbl in labels:
        inc = buckets[lbl]["income_paise"]
        exp = buckets[lbl]["expense_paise"]
        trend.append(
            {
                "month": lbl,
                "income_paise": inc,
                "expense_paise": exp,
                "income": paise_to_amount_str(inc),
                "expense": paise_to_amount_str(exp),
                "income_num": paise_to_float(inc),
                "expense_num": paise_to_float(exp),
            }
        )
    return trend
