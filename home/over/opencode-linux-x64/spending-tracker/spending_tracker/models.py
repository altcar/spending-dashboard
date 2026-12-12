"""Core data model for normalized bank transactions."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from dateutil import parser as date_parser


def parse_date(value: Any, dayfirst: bool = True) -> date:
    """Parse a date from a string, date or datetime. UK/HK dates default to day-first."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if value is None:
        raise ValueError("empty date")
    text = str(value).strip()
    if not text:
        raise ValueError("empty date")
    return date_parser.parse(text, dayfirst=dayfirst, fuzzy=False).date()


def parse_amount(value: Any) -> float:
    """Parse a money value like 'HK$1,234.50', '(98.00)' or -1234.5 into a float."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    text = str(value or "").strip()
    if not text:
        return 0.0
    negative_parens = text.startswith("(") and text.endswith(")")
    cleaned = text.strip("()")
    cleaned = cleaned.replace(",", "")
    cleaned = re.sub(r"[^\d.\-+]", "", cleaned)
    if cleaned in ("", "-", ".", "+"):
        return 0.0
    try:
        number = float(cleaned)
    except ValueError as exc:
        raise ValueError(f"cannot parse amount: {value!r}") from exc
    return -number if negative_parens else number


@dataclass
class Transaction:
    """One normalized transaction.

    Amount convention: **positive = money OUT (spending), negative = money IN**.
    Adapters are responsible for converting their bank's native sign convention.
    """

    date: date
    description: str
    amount: float
    currency: str
    account: str
    category: str = "Uncategorized"
    source: str = ""
    raw: str = ""
    id: str = field(default="")

    def __post_init__(self) -> None:
        if isinstance(self.date, str):
            self.date = parse_date(self.date)
        elif isinstance(self.date, datetime):
            self.date = self.date.date()
        if not isinstance(self.date, date):
            raise ValueError(f"invalid date: {self.date!r}")
        self.amount = float(self.amount or 0.0)
        self.description = " ".join(str(self.description or "").split())
        self.currency = (self.currency or "").upper()
        self.account = str(self.account or "").strip()
        if not self.id:
            self.id = self.compute_id()

    def compute_id(self) -> str:
        key = "|".join(
            [
                self.date.isoformat(),
                self.account.lower(),
                self.description.lower(),
                f"{self.amount:.2f}",
                self.currency,
            ]
        )
        return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]

    @property
    def is_spend(self) -> bool:
        return self.amount > 0

    @property
    def is_income(self) -> bool:
        return self.amount < 0

    @property
    def abs_amount(self) -> float:
        return abs(self.amount)

    @property
    def month(self) -> str:
        return self.date.strftime("%Y-%m")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "date": self.date.isoformat(),
            "account": self.account,
            "description": self.description,
            "amount": round(self.amount, 2),
            "currency": self.currency,
            "category": self.category,
            "source": self.source,
        }
