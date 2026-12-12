"""End-to-end orchestration: fetch -> store -> analyze -> export."""

from __future__ import annotations

import logging
from datetime import date
from pathlib import Path
from typing import Any

from .adapters import build_adapter
from .ai import AiAnalyzer, OpenCodeAiAnalyzer
from .analysis import (
    category_totals,
    find_anomalies,
    find_recurring,
    monthly_summary,
    rule_based_summary,
)
from .categorizer import Categorizer
from .config import Config, load_config
from .exporters import export_excel
from .storage import SqliteStore

log = logging.getLogger(__name__)


def fetch_accounts(config: Config, store: SqliteStore) -> tuple[int, int]:
    categorizer = Categorizer(config.merchant_rules)
    added_total = skipped_total = 0
    for account in config.accounts:
        try:
            adapter = build_adapter(account, config)
            transactions = adapter.fetch()
            categorizer.apply(transactions)
            added, skipped = store.upsert_many(transactions)
            added_total += added
            skipped_total += skipped
            print(f"  {account.name}: {len(transactions)} read, {added} new, {skipped} duplicate")
        except Exception as exc:
            print(f"  {account.name}: SKIPPED - {exc}")
            log.debug("adapter failed for %s", account.name, exc_info=True)
    return added_total, skipped_total


def apply_rule_categories(config: Config, store: SqliteStore) -> int:
    categorizer = Categorizer(config.merchant_rules)
    changed = 0
    for tx in store.all():
        if tx.category != "Uncategorized":
            continue
        category = categorizer.category_for(tx.description)
        if category:
            tx.category = category
            store.update_category(tx.id, category)
            changed += 1
    return changed


def run(
    config_path: str | Path = "config.yaml",
    use_ai: bool = True,
    do_fetch: bool = True,
    do_export: bool = True,
    since: date | None = None,
) -> dict[str, Any]:
    config = load_config(config_path)
    store = SqliteStore(config.database)

    if do_fetch:
        print("Fetching accounts...")
        fetch_accounts(config, store)
    apply_rule_categories(config, store)

    transactions = store.all(start=since)
    if not transactions:
        print("No transactions in the store yet. Add a CSV or fix adapter credentials.")
        return {"count": 0}

    if str(config.ai.get("provider", "openai")).lower() == "opencode":
        ai = OpenCodeAiAnalyzer(config.ai)
    else:
        ai = AiAnalyzer(config.ai)
    if use_ai and not ai.available:
        print("AI review skipped (set ai.enabled: true and a provider to enable).")

    if use_ai and ai.available:
        uncategorized = [t for t in transactions if t.category == "Uncategorized"]
        mapping = ai.categorize(uncategorized)
        for tx in uncategorized:
            category = mapping.get(tx.id)
            if category:
                tx.category = category
                store.update_category(tx.id, category)
        if mapping:
            print(f"  AI categorized {len(mapping)} transaction(s).")

    monthly = monthly_summary(transactions)
    categories = category_totals(transactions)
    recurring = find_recurring(transactions)
    anomalies = find_anomalies(transactions)
    base_summary = rule_based_summary(monthly, categories, recurring, anomalies)
    if ai.available and isinstance(ai, OpenCodeAiAnalyzer):
        summary = ai.summarize(monthly, categories, recurring, anomalies, base_summary)
    elif ai.available:
        summary = ai.summarize(monthly, categories, recurring, anomalies)
    else:
        summary = ""
    if not summary:
        summary = base_summary

    result: dict[str, Any] = {
        "count": len(transactions),
        "months": len(monthly),
        "categories": len(categories),
        "recurring": len(recurring),
        "anomalies": len(anomalies),
        "excel": "",
    }
    if do_export:
        result["excel"] = export_excel(
            config.excel_path, transactions, monthly, categories,
            recurring, anomalies, summary,
        )
        print(f"Wrote {result['excel']}")
    store.close()
    return result
