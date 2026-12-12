"""Account adapters."""

from __future__ import annotations

from typing import Any

from ..config import AccountConfig
from .base import BaseAdapter
from .csv_adapter import CsvAdapter
from .enable_banking import EnableBankingAdapter
from .hangseng import HangSengAdapter
from .plaid import PlaidAdapter
from .truelayer import TrueLayerAdapter

_REGISTRY: dict[str, type[BaseAdapter]] = {
    "csv": CsvAdapter,
    "truelayer": TrueLayerAdapter,
    "plaid": PlaidAdapter,
    "enablebanking": EnableBankingAdapter,
    "hangseng": HangSengAdapter,
}


def build_adapter(account: AccountConfig, config: object = None) -> BaseAdapter:
    adapter_cls = _REGISTRY.get(account.adapter)
    if adapter_cls is None:
        raise ValueError(
            f"unknown adapter {account.adapter!r}; options: {', '.join(_REGISTRY)}"
        )
    adapter = adapter_cls(account.name, account.currency, dict(account.settings))
    adapter._cfg = config  # used to locate the Enable Banking sessions file
    return adapter


__all__ = [
    "BaseAdapter", "CsvAdapter", "TrueLayerAdapter", "PlaidAdapter",
    "EnableBankingAdapter", "HangSengAdapter", "build_adapter",
]
