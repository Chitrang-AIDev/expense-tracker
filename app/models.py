from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from flask_login import UserMixin
from sqlalchemy import func, text
from werkzeug.security import check_password_hash, generate_password_hash
from . import db

DEFAULT_CATEGORIES = [
    ("Food", "expense"),
    ("Travel", "expense"),
    ("Bills", "expense"),
    ("Entertainment", "expense"),
    ("Shopping", "expense"),
    ("Health", "expense"),
    ("Salary", "income"),
    ("Freelance", "income"),
]


class User(UserMixin, db.Model):
    __tablename__ = "users"
    __table_args__ = (
        db.Index("uq_users_username_lower", func.lower(text("username")), unique=True),
        db.Index("uq_users_email_lower", func.lower(text("email")), unique=True),
    )

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(64), unique=True, nullable=False, index=True)
    email = db.Column(db.String(120), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc)
    )

    categories = db.relationship(
        "Category", backref="user", lazy="dynamic", cascade="all, delete-orphan"
    )
    transactions = db.relationship(
        "Transaction", backref="user", lazy="dynamic", cascade="all, delete-orphan"
    )
    budgets = db.relationship(
        "Budget", backref="user", lazy="dynamic", cascade="all, delete-orphan"
    )

    def set_password(self, raw_password: str) -> None:
        self.password_hash = generate_password_hash(raw_password)

    def check_password(self, raw_password: str) -> bool:
        return check_password_hash(self.password_hash, raw_password)


class Category(db.Model):
    __tablename__ = "categories"
    __table_args__ = (
        db.UniqueConstraint("user_id", "name", name="uq_user_category_name"),
        db.CheckConstraint("kind IN ('income', 'expense')", name="ck_category_kind"),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name = db.Column(db.String(50), nullable=False)
    kind = db.Column(db.String(10), nullable=False, default="expense")

    transactions = db.relationship("Transaction", backref="category", lazy="dynamic")
    budgets = db.relationship(
        "Budget", backref="category", lazy="dynamic", cascade="all, delete-orphan"
    )


class Transaction(db.Model):
    __tablename__ = "transactions"
    __table_args__ = (
        db.CheckConstraint("amount_paise > 0", name="ck_tx_amount_positive"),
        db.CheckConstraint("tx_type IN ('income', 'expense')", name="ck_tx_type"),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    category_id = db.Column(
        db.Integer, db.ForeignKey("categories.id", ondelete="SET NULL"), nullable=True, index=True
    )
    tx_type = db.Column(db.String(10), nullable=False, index=True)
    amount_paise = db.Column(db.BigInteger, nullable=False)
    tx_date = db.Column(db.Date, nullable=False, default=date.today, index=True)
    note = db.Column(db.String(255), nullable=True)
    created_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc)
    )

    @property
    def amount(self) -> Decimal:
        return (Decimal(self.amount_paise) / Decimal(100)).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )

    @amount.setter
    def amount(self, value: Decimal | float | int | str) -> None:
        dec = Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        if dec <= 0:
            raise ValueError("Amount must be greater than zero.")
        self.amount_paise = int((dec * 100).to_integral_value())


class Budget(db.Model):
    __tablename__ = "budgets"
    __table_args__ = (
        db.CheckConstraint("limit_paise > 0", name="ck_budget_limit_positive"),
        db.UniqueConstraint("user_id", "category_id", "month", name="uq_user_cat_month_budget"),
        db.Index(
            "uq_user_overall_month_budget",
            "user_id",
            "month",
            unique=True,
            sqlite_where=text("category_id IS NULL"),
            postgresql_where=text("category_id IS NULL"),
        ),
    )

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(
        db.Integer, db.ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    category_id = db.Column(
        db.Integer, db.ForeignKey("categories.id", ondelete="CASCADE"), nullable=True, index=True
    )
    month = db.Column(db.String(7), nullable=False, index=True)
    limit_paise = db.Column(db.BigInteger, nullable=False)
    created_at = db.Column(
        db.DateTime, nullable=False, default=lambda: datetime.now(timezone.utc)
    )
    updated_at = db.Column(
        db.DateTime,
        nullable=False,
        default=lambda: datetime.now(timezone.utc),
        onupdate=lambda: datetime.now(timezone.utc),
    )
