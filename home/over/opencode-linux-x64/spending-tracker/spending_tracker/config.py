"""Configuration loading with paths resolved relative to the config file."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

try:
    from dotenv import load_dotenv
except ImportError:  # python-dotenv is optional
    def load_dotenv(*_: object, **__: object) -> None:
        return None

_ENV_PATTERN = re.compile(r"\$\{([A-Z0-9_]+)\}")


def _expand_env(value: Any) -> Any:
    if isinstance(value, str):
        return _ENV_PATTERN.sub(lambda m: os.getenv(m.group(1), ""), value)
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    return value


def resolve_path(value: str, base: Path) -> str:
    path = Path(os.path.expanduser(str(value)))
    if not path.is_absolute():
        path = base / path
    return str(path.resolve())


@dataclass
class AccountConfig:
    name: str
    adapter: str
    currency: str = ""
    settings: dict[str, Any] = field(default_factory=dict)


@dataclass
class Config:
    database: str
    output_dir: str
    excel_filename: str
    reporting_currency: str
    sessions_path: str
    accounts: list[AccountConfig]
    merchant_rules: list[tuple[str, str]]
    ai: dict[str, Any]
    base_dir: Path = field(default_factory=Path.cwd)

    @property
    def excel_path(self) -> str:
        return str(Path(self.output_dir) / self.excel_filename)


def load_config(path: str | Path) -> Config:
    config_path = Path(path).expanduser().resolve()
    if not config_path.exists():
        raise FileNotFoundError(f"config not found: {config_path}")
    load_dotenv(config_path.parent / ".env")
    load_dotenv(Path.cwd() / ".env")
    with config_path.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle) or {}
    raw = _expand_env(raw)
    base = config_path.parent

    database = resolve_path(raw.get("database", "data/transactions.db"), base)
    output_dir = resolve_path(raw.get("output_dir", "output"), base)

    accounts = []
    for item in raw.get("accounts", []):
        settings = dict(item.get("settings") or {})
        for key in ("path", "file", "csv_path", "sessions_path"):
            if key in settings and settings[key]:
                settings[key] = resolve_path(str(settings[key]), base)
        accounts.append(
            AccountConfig(
                name=str(item.get("name", "Unnamed account")),
                adapter=str(item.get("adapter", "csv")).lower(),
                currency=str(item.get("currency", "")).upper(),
                settings=settings,
            )
        )

    rules = []
    for entry in raw.get("categorization", {}).get("merchant_rules", []):
        if isinstance(entry, (list, tuple)) and len(entry) == 2:
            rules.append((str(entry[0]), str(entry[1])))

    ai = dict(raw.get("ai") or {})
    ai.setdefault("enabled", False)
    ai.setdefault("provider", "openai")
    ai.setdefault("base_url", "https://api.openai.com/v1")
    ai.setdefault("model", "gpt-4o-mini")
    ai.setdefault("api_key_env", "OPENAI_API_KEY")

    return Config(
        database=database,
        output_dir=output_dir,
        excel_filename=str(raw.get("excel_filename", "spending_report.xlsx")),
        reporting_currency=str(raw.get("reporting_currency", "")).upper(),
        sessions_path=resolve_path(
            raw.get("sessions_path", "data/enablebanking_sessions.json"), base
        ),
        accounts=accounts,
        merchant_rules=rules,
        ai=ai,
        base_dir=base,
    )
