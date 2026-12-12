"""Command-line entry point: python -m spending_tracker.cli [command]."""

from __future__ import annotations

import argparse
import shutil
from datetime import date
from pathlib import Path

from .config import load_config
from .pipeline import run
from .storage import SqliteStore


def main() -> None:
    parser = argparse.ArgumentParser(description="Bank transactions -> Excel + AI review")
    parser.add_argument(
        "command",
        nargs="?",
        default="run",
        choices=["run", "fetch", "export", "init", "stats", "auth", "import-csv"],
        help="run (default): fetch, analyze and export",
    )
    parser.add_argument("--provider", default="enablebanking", help="auth provider")
    parser.add_argument("--aspsp", default="", help="bank name, e.g. 'HSBC UK'")
    parser.add_argument("--country", default="GB", help="two-letter country code")
    parser.add_argument("--label", default="", help="name for the saved session")
    parser.add_argument("--consent-file", default="", help="custom Hang Seng consent JSON")
    parser.add_argument("--path", default="", help="CSV path for import-csv")
    parser.add_argument("--account", default="", help="account name for import-csv")
    parser.add_argument("--bank", default="auto", help="hsbc | revolut | hangseng | auto")
    parser.add_argument("--currency", default="", help="currency for import-csv")
    parser.add_argument("--list-banks", action="store_true", help="list available banks")
    parser.add_argument("--config", default="config.yaml", help="path to config.yaml")
    parser.add_argument("--no-ai", action="store_true", help="disable the LLM pass")
    parser.add_argument("--since", help="only export transactions from YYYY-MM-DD")
    parser.add_argument("--output", help="override the Excel output path")
    args = parser.parse_args()

    if args.command == "init":
        source = Path(__file__).resolve().parent.parent / "config.example.yaml"
        target = Path(args.config)
        if target.exists():
            raise SystemExit(f"{target} already exists")
        shutil.copy(source, target)
        print(f"Created {target} - edit it, then run: python -m spending_tracker.cli run")
        return

    config = load_config(args.config)

    if args.command == "auth":
        if args.provider == "enablebanking":
            from .adapters.enable_banking import authorize
            authorize(config, args.aspsp, args.country, args.label, args.list_banks)
        elif args.provider == "hangseng":
            from .adapters.hangseng import authorize
            label = args.label or "Hang Seng HK"
            settings = {}
            for account in config.accounts:
                if account.name == label or account.settings.get("session") == label:
                    settings = dict(account.settings)
                    break
            authorize(config, label, args.consent_file, settings)
        else:
            raise SystemExit(f"unsupported auth provider: {args.provider}")
        return

    if args.command == "import-csv":
        from pathlib import Path as _Path
        from .adapters import build_adapter
        from .categorizer import Categorizer
        from .config import AccountConfig

        if not args.path:
            raise SystemExit("import-csv needs --path <file.csv>")
        path = _Path(args.path).expanduser()
        if not path.is_absolute():
            path = (_Path.cwd() / path).resolve()
        settings = {"path": str(path), "preset": args.bank}
        account = AccountConfig(
            name=args.account or path.stem,
            adapter="csv",
            currency=args.currency.upper(),
            settings=settings,
        )
        transactions = build_adapter(account, config).fetch()
        Categorizer(config.merchant_rules).apply(transactions)
        with SqliteStore(config.database) as store:
            added, skipped = store.upsert_many(transactions)
        print(f"Imported {len(transactions)} from {path} ({added} new, {skipped} duplicate)")
        run(args.config, use_ai=not args.no_ai, do_fetch=False, do_export=True)
        return

    if args.command == "stats":
        with SqliteStore(config.database) as store:
            print(f"Stored transactions: {store.count()}")
        return

    if args.command == "fetch":
        from .pipeline import fetch_accounts
        with SqliteStore(config.database) as store:
            added, skipped = fetch_accounts(config, store)
        print(f"Added {added}, duplicates {skipped}")
        return

    since = date.fromisoformat(args.since) if args.since else None
    result = run(
        args.config,
        use_ai=not args.no_ai,
        do_fetch=args.command == "run",
        do_export=args.command in ("run", "export"),
        since=since,
    )
    if args.output and result.get("excel"):
        shutil.move(result["excel"], args.output)
        print(f"Moved report to {args.output}")


if __name__ == "__main__":
    main()
