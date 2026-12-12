"""Bank CSV importer with auto-detection for HSBC, Revolut and Hang Seng exports.

Usage in config.yaml:
  - name: HSBC UK
    adapter: csv
    currency: GBP
    settings:
      path: data/hsbc_uk.csv
      preset: hsbc            # hsbc | revolut | hangseng | auto (default)
      # Or set columns explicitly:
      # date_column: "Transaction Date"
      # debit_column: Debit
      # credit_column: Credit

`auto` (the default) detects the layout from the header row, so mixed formats
work without configuration. Separate Debit/Credit columns and signed Amount
columns are both supported.
"""

from __future__ import annotations

import csv
import logging
import re
from pathlib import Path
from typing import Any

from ..models import Transaction, parse_amount, parse_date
from .base import BaseAdapter

log = logging.getLogger(__name__)

ENCODINGS = ("utf-8-sig", "utf-8", "gb18030", "cp1252")

HEADER_ALIASES: dict[str, tuple[str, ...]] = {
    "date": ("date", "transaction date", "booking date", "completed date", "posted date",
             "value date", "transaction datetime", "日期", "交易日"),
    "description": ("description", "transaction description", "details", "merchant",
                    "payee", "narrative", "particulars", "摘要", "交易描述"),
    "amount": ("amount", "transaction amount", "value", "amt", "金额"),
    "debit": ("debit", "debit amount", "money out", "withdrawal", "paid out",
              "withdraw", "支出", "提款"),
    "credit": ("credit", "credit amount", "money in", "deposit", "paid in",
               "收入", "存款"),
    "currency": ("currency", "currency code", "ccy", "币种"),
    "balance": ("balance", "running balance", "余额"),
}

PRESETS: dict[str, dict[str, Any]] = {
    "hangseng": {
        "date_column": "Date", "description_column": "Description",
        "amount_column": "Amount", "spend_is_negative": True, "dayfirst": True,
    },
    "revolut": {
        "date_column": "Date", "description_column": "Description",
        "amount_column": "Amount", "currency_column": "Currency",
        "spend_is_negative": True, "dayfirst": False,
    },
    "hsbc": {
        "date_column": "Date", "description_column": "Description",
        "debit_column": "Debit", "credit_column": "Credit",
        "currency_column": "Currency", "dayfirst": True,
    },
}


def _normalize(value: str) -> str:
    return re.sub(r"[\s_\-]+", " ", str(value or "").strip().lower())


def _match(header: str, key: str) -> bool:
    text = _normalize(header)
    return any(text == alias or alias in text for alias in HEADER_ALIASES[key])


def _read_text(path: Path) -> str:
    last: Exception | None = None
    for encoding in ENCODINGS:
        try:
            return path.read_text(encoding=encoding)
        except UnicodeDecodeError as exc:
            last = exc
    raise ValueError(f"could not decode {path}: {last}")


def detect_layout(path: str | Path) -> dict[str, Any]:
    """Find the header row and map it to canonical column names."""
    file_path = Path(path)
    if not file_path.exists():
        raise FileNotFoundError(f"statement CSV not found: {file_path}")
    text = _read_text(file_path)
    lines = text.splitlines()[:40]
    delimiter = ","
    try:
        delimiter = csv.Sniffer().sniff(text[:8192], delimiters=",;\t|").delimiter
    except csv.Error:
        pass

    chosen: tuple[int, list[str]] | None = None
    for index, line in enumerate(lines):
        cells = [c.strip() for c in next(csv.reader([line], delimiter=delimiter), [])]
        if any(_match(c, "date") for c in cells) and any(
            _match(c, "amount") or _match(c, "debit") or _match(c, "credit") for c in cells
        ):
            chosen = (index, cells)
            break
    headerless = False
    if chosen is None:
        first = next(csv.reader([lines[0]], delimiter=delimiter), []) if lines else []
        # HSBC's real-time transaction CSV has no header: date,description,amount
        if len(first) >= 3:
            try:
                parse_date(first[0])
                headerless = True
            except (ValueError, TypeError):
                pass
        chosen = (0, first)

    skip_rows, headers = chosen
    mapping: dict[str, str] = {}
    if headerless:
        mapping = {"date": "col1", "description": "col2", "amount": "col3"}
        headers = ["col1", "col2", "col3"] + [f"col{i}" for i in range(4, len(headers) + 1)]
    else:
        for key in HEADER_ALIASES:
            for header in headers:
                if _match(header, key):
                    mapping[key] = header
                    break
    return {"skip_rows": skip_rows, "headers": headers, "columns": mapping,
            "delimiter": delimiter, "header": not headerless}


def read_csv_rows(path: str | Path, skip_rows: int = 0, delimiter: str = ",",
                  header: bool = True) -> tuple[list[str], list[dict[str, str]]]:
    text = _read_text(Path(path))
    handle = text.splitlines(keepends=True)[skip_rows:]
    if not header:
        reader = csv.reader(handle, delimiter=delimiter)
        rows: list[dict[str, str]] = []
        headers: list[str] = []
        for raw in reader:
            if not headers:
                headers = [f"col{i + 1}" for i in range(len(raw))]
            rows.append({headers[i]: (raw[i].strip() if i < len(raw) else "")
                         for i in range(len(headers))})
        return headers, rows
    dict_reader = csv.DictReader(handle, delimiter=delimiter)
    headers = [h.strip() for h in (dict_reader.fieldnames or [])]
    rows = [
        {(k or "").strip(): (v or "").strip() for k, v in row.items()}
        for row in dict_reader
    ]
    return headers, rows


class CsvAdapter(BaseAdapter):
    def validate(self) -> None:
        path = self.settings.get("path")
        if not path:
            raise ValueError(f"[{self.account}] csv adapter needs 'settings.path'")
        if not Path(path).exists():
            raise FileNotFoundError(f"[{self.account}] CSV not found: {path}")

    def _effective_settings(self) -> dict[str, Any]:
        self.validate()
        path = str(self.settings["path"])
        layout = detect_layout(path)
        preset_name = str(self.settings.get("preset") or "auto").lower()
        if preset_name == "auto":
            lowered = Path(path).name.lower()
            if "hsbc" in lowered:
                preset_name = "hsbc"
            elif "revolut" in lowered:
                preset_name = "revolut"
            elif "hang" in lowered or "hase" in lowered:
                preset_name = "hangseng"
        preset = dict(PRESETS.get(preset_name, {}))

        columns = layout["columns"]
        effective = dict(preset)
        effective["date_column"] = self.settings.get("date_column") or columns.get("date") or preset.get("date_column")
        effective["description_column"] = self.settings.get("description_column") or columns.get("description") or preset.get("description_column")
        effective["amount_column"] = self.settings.get("amount_column") or columns.get("amount") or preset.get("amount_column")
        effective["debit_column"] = self.settings.get("debit_column") or columns.get("debit") or preset.get("debit_column")
        effective["credit_column"] = self.settings.get("credit_column") or columns.get("credit") or preset.get("credit_column")
        effective["currency_column"] = self.settings.get("currency_column") or columns.get("currency") or preset.get("currency_column")
        effective["category_column"] = self.settings.get("category_column") or columns.get("category")
        if not layout["header"]:
            # Headerless exports only have the three positional columns.
            effective["debit_column"] = None
            effective["credit_column"] = None
            effective["currency_column"] = None
            effective["category_column"] = None
        effective["skip_rows"] = int(self.settings.get("skip_rows", layout["skip_rows"]))
        effective["delimiter"] = layout["delimiter"]
        effective["header"] = bool(self.settings.get("header", layout["header"]))
        effective["dayfirst"] = bool(self.settings.get("dayfirst", preset.get("dayfirst", True)))
        if "spend_is_negative" in self.settings:
            effective["spend_is_negative"] = bool(self.settings["spend_is_negative"])
        else:
            effective["spend_is_negative"] = bool(preset.get("spend_is_negative", True))
        effective["preset"] = preset_name
        return effective

    def fetch(self) -> list[Transaction]:
        settings = self._effective_settings()
        headers, rows = read_csv_rows(
            self.settings["path"], settings["skip_rows"], settings["delimiter"],
            header=settings["header"],
        )
        needed = [settings.get("date_column"), settings.get("description_column")]
        if not settings.get("debit_column") and not settings.get("credit_column"):
            needed.append(settings.get("amount_column"))
        missing = [name for name in needed if name and name not in headers]
        if missing:
            raise ValueError(
                f"[{self.account}] columns not found: {missing}. Available: {headers}"
            )

        transactions: list[Transaction] = []
        skipped = 0
        for row in rows:
            if not any(row.values()):
                continue
            try:
                tx_date = parse_date(row.get(settings["date_column"], ""),
                                     dayfirst=settings["dayfirst"])
                description = row.get(settings["description_column"], "") or "(no description)"
                debit = settings.get("debit_column")
                credit = settings.get("credit_column")
                if debit or credit:
                    raw_debit = parse_amount(row.get(debit, "0")) if debit else 0.0
                    raw_credit = parse_amount(row.get(credit, "0")) if credit else 0.0
                    amount = abs(raw_debit) - abs(raw_credit)
                else:
                    raw = parse_amount(row.get(settings["amount_column"], "0"))
                    amount = -raw if settings["spend_is_negative"] else raw

                currency_col = settings.get("currency_column")
                currency = (row.get(currency_col, "") if currency_col else "") or self.currency
                category_col = settings.get("category_column")
                transactions.append(
                    Transaction(
                        date=tx_date,
                        description=description,
                        amount=amount,
                        currency=currency,
                        account=self.account,
                        category=(row.get(category_col, "") if category_col else "") or "Uncategorized",
                        source=f"csv:{settings['preset']}",
                        raw=" | ".join(f"{k}={v}" for k, v in row.items() if v),
                    )
                )
            except (ValueError, TypeError, OverflowError) as exc:
                skipped += 1
                log.debug("skipping CSV row in %s: %s", self.account, exc)
        if skipped:
            log.warning("[%s] skipped %d unparseable row(s)", self.account, skipped)
        return transactions
