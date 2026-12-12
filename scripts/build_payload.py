"""Build the JSON payload uploaded to Workers KV for the web dashboard."""

from __future__ import annotations

import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from openpyxl import load_workbook

from spending_tracker.analysis import (
    category_totals,
    find_anomalies,
    find_recurring,
    monthly_summary,
)
from spending_tracker.config import load_config
from spending_tracker.storage import SqliteStore



def cell(value: object) -> object:
    if isinstance(value, (datetime, date)):
        return value.isoformat()[:10]
    if value is None:
        return ""
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def main() -> None:
    config = load_config(ROOT / "config.yaml")
    with SqliteStore(config.database) as store:
        transactions = store.all()

    if Path(config.excel_path).exists():
        workbook = load_workbook(config.excel_path, data_only=True)
        sheets = [
            {"name": ws.title, "rows": [[cell(v) for v in row] for row in ws.iter_rows(values_only=True)]}
            for ws in workbook.worksheets
        ]
        review = workbook["Review"]["A3"].value if "Review" in workbook.sheetnames else ""
    else:
        sheets = []
        review = "No data imported yet. Add your own CSV exports in data/ and run the pipeline."

    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "transactions": [tx.to_dict() for tx in transactions],
        "monthly": monthly_summary(transactions),
        "categories": category_totals(transactions),
        "recurring": find_recurring(transactions),
        "anomalies": find_anomalies(transactions),
        "review": review or "",
        "workbook": sheets,
    }

    out = ROOT / "worker" / "payload.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"Wrote {out} ({out.stat().st_size:,} bytes, {len(transactions)} transactions)")


if __name__ == "__main__":
    main()
