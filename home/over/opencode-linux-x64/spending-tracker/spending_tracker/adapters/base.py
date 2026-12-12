"""Adapter contract: every source returns a list of normalized Transactions."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from ..models import Transaction


class BaseAdapter(ABC):
    def __init__(self, account: str, currency: str, settings: dict[str, Any]):
        self.account = account
        self.currency = currency
        self.settings = settings

    @property
    def name(self) -> str:
        return self.account

    @abstractmethod
    def fetch(self) -> list[Transaction]:
        """Return transactions in this source's native sign convention normalized
        to the shared convention: positive = money OUT, negative = money IN."""
        raise NotImplementedError

    def validate(self) -> None:
        """Optional pre-flight check. Raise ValueError with a helpful message."""
        return None
