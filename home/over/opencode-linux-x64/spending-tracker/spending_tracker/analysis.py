"""Deterministic analysis: recurring charges, anomalies, per-currency roll-ups."""

from __future__ import annotations

import re
import statistics
from collections import defaultdict
from typing import Any, Iterable

from .models import Transaction

_PREFIXES = (
    "pos ", "purchase ", "payment ", "debit card ", "credit card ",
    "contactless ", "online ", "direct debit ", "bacs ", "faster payment ",
    "atm withdrawal ", "cash withdrawal ", "card payment ",
)


def normalize_merchant(description: str) -> str:
    text = (description or "").lower()
    text = re.sub(r"\*+\d+", " ", text)
    text = re.sub(r"\b\d{3,}\b", " ", text)
    text = re.sub(r"[^\w\s]", " ", text)
    for prefix in _PREFIXES:
        text = re.sub(r"^" + re.escape(prefix), "", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text or (description or "").lower()


def _frequency(gap: float) -> str:
    if gap <= 10:
        return "Weekly"
    if gap <= 45:
        return "Monthly"
    if gap <= 100:
        return "Quarterly"
    if gap <= 380:
        return "Yearly"
    return "Irregular"


def _currency(tx: Transaction) -> str:
    return tx.currency or "UNK"


def find_recurring(
    transactions: Iterable[Transaction], min_occurrences: int = 2
) -> list[dict[str, Any]]:
    groups: dict[tuple[str, float, str], list[Transaction]] = defaultdict(list)
    for tx in transactions:
        if not tx.is_spend:
            continue
        key = (normalize_merchant(tx.description), round(tx.abs_amount, 1), _currency(tx))
        groups[key].append(tx)

    results: list[dict[str, Any]] = []
    for (merchant, amount, currency), items in groups.items():
        if len(items) < min_occurrences:
            continue
        items.sort(key=lambda t: t.date)
        gaps = [(items[i].date - items[i - 1].date).days for i in range(1, len(items))]
        median_gap = statistics.median(gaps) if gaps else 0
        results.append(
            {
                "merchant": merchant.title(),
                "amount": round(amount, 2),
                "currency": currency,
                "count": len(items),
                "frequency": _frequency(median_gap),
                "first_seen": items[0].date.isoformat(),
                "last_seen": items[-1].date.isoformat(),
                "total": round(sum(t.amount for t in items), 2),
            }
        )
    results.sort(key=lambda row: (-row["count"], row["merchant"]))
    return results


def find_anomalies(transactions: Iterable[Transaction]) -> list[dict[str, Any]]:
    txns = list(transactions)
    findings: dict[tuple[str, str], dict[str, Any]] = {}

    def add(tx: Transaction, reason: str) -> None:
        findings.setdefault(
            (tx.id, reason),
            {
                "id": tx.id,
                "date": tx.date.isoformat(),
                "account": tx.account,
                "description": tx.description,
                "amount": round(tx.amount, 2),
                "currency": tx.currency,
                "category": tx.category,
                "reason": reason,
            },
        )

    by_group: dict[tuple[str, str], list[Transaction]] = defaultdict(list)
    for tx in txns:
        if tx.is_spend:
            by_group[(tx.category, _currency(tx))].append(tx)

    for (category, currency), items in by_group.items():
        if len(items) < 5:
            continue
        values = [t.amount for t in items]
        mean = statistics.mean(values)
        stdev = statistics.stdev(values) if len(values) > 1 else 0.0
        median = statistics.median(values)
        for tx in items:
            if (
                stdev > 0
                and tx.amount > mean + 2 * stdev
                and tx.amount > median * 2
                and tx.amount >= 100
            ):
                ratio = tx.amount / median if median else 0
                add(tx, f"Unusually large for {category} ({ratio:.1f}x typical)")

    seen: dict[tuple[Any, ...], Transaction] = {}
    for tx in txns:
        key = (
            tx.date,
            normalize_merchant(tx.description),
            round(tx.amount, 2),
            _currency(tx),
        )
        if key in seen:
            add(tx, "Possible duplicate charge (same day, merchant and amount)")
        else:
            seen[key] = tx

    for tx in txns:
        if (
            tx.is_spend
            and tx.amount >= 500
            and tx.category not in ("Income", "Transfer", "Housing")
            and abs(tx.amount % 100) < 0.01
        ):
            add(tx, "Large round-number charge - worth a second look")

    rows = list(findings.values())
    rows.sort(key=lambda row: (row["date"], row["amount"]), reverse=True)
    return rows


def monthly_summary(transactions: Iterable[Transaction]) -> list[dict[str, Any]]:
    """Roll up by month AND currency; currencies are never silently added together."""
    months: dict[tuple[str, str], dict[str, Any]] = {}
    for tx in transactions:
        key = (tx.month, _currency(tx))
        row = months.setdefault(
            key,
            {
                "month": key[0],
                "currency": key[1],
                "total_spend": 0.0,
                "total_income": 0.0,
                "count": 0,
                "categories": defaultdict(float),
            },
        )
        row["count"] += 1
        category_label = f"{tx.category} ({key[1]})"
        if tx.is_spend:
            row["total_spend"] += tx.amount
            row["categories"][category_label] += tx.amount
        else:
            row["total_income"] += tx.abs_amount

    results: list[dict[str, Any]] = []
    for key in sorted(months):
        row = months[key]
        results.append(
            {
                "month": row["month"],
                "currency": row["currency"],
                "total_spend": round(row["total_spend"], 2),
                "total_income": round(row["total_income"], 2),
                "net": round(row["total_income"] - row["total_spend"], 2),
                "count": row["count"],
                "categories": {
                    k: round(v, 2) for k, v in sorted(row["categories"].items())
                },
            }
        )
    return results


def category_totals(transactions: Iterable[Transaction]) -> list[dict[str, Any]]:
    totals: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0.0, 0])
    for tx in transactions:
        if tx.is_spend:
            key = (tx.category, _currency(tx))
            totals[key][0] += tx.amount
            totals[key][1] += 1
    rows = [
        {
            "category": category,
            "currency": currency,
            "total": round(values[0], 2),
            "count": values[1],
            "average": round(values[0] / values[1], 2) if values[1] else 0,
        }
        for (category, currency), values in totals.items()
    ]
    rows.sort(key=lambda row: -row["total"])
    return rows


def rule_based_summary(
    monthly: list[dict[str, Any]],
    categories: list[dict[str, Any]],
    recurring: list[dict[str, Any]],
    anomalies: list[dict[str, Any]],
) -> str:
    if not monthly:
        return "No transactions were found yet."
    lines = [
        f"Statement check across {len(monthly)} month/currency group(s). "
        "Totals are kept separate per currency (no FX conversion)."
    ]
    by_currency: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in monthly:
        by_currency[row["currency"]].append(row)
    for currency, rows in sorted(by_currency.items()):
        latest = rows[-1]
        spent = sum(r["total_spend"] for r in rows)
        lines.append(
            f"{currency}: spent {spent:,.2f} in total; most recent month "
            f"({latest['month']}) {latest['total_spend']:,.2f} across "
            f"{latest['count']} transactions."
        )
        cat_rows = [c for c in categories if c["currency"] == currency][:3]
        if cat_rows:
            lines.append(
                "  Top categories: "
                + ", ".join(f"{c['category']} ({c['total']:,.2f})" for c in cat_rows)
            )
    if recurring:
        lines.append(
            f"{len(recurring)} recurring charge pattern(s) detected - see the Recurring sheet."
        )
    lines.append(f"{len(anomalies)} item(s) flagged for review - see the Anomalies sheet.")
    return "\n".join(lines)
