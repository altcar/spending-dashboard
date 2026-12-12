"""TrueLayer Open Banking adapter (HSBC UK, Revolut and other UK/EU banks).

Setup:
  1. Create an app at https://console.truelayer.com and grant `accounts` +
     `transactions` permissions.
  2. Complete a consent flow once so the connection exists (sandbox can use
     client_credentials directly).
  3. Set TRUELAYER_CLIENT_ID / TRUELAYER_CLIENT_SECRET in your environment.

Note: TrueLayer reports `amount` positive for money coming IN, so we negate it.
"""

from __future__ import annotations

import os
import time
from typing import Any

import requests

from ..models import Transaction
from .base import BaseAdapter


class TrueLayerAdapter(BaseAdapter):
    TOKEN_URL = "https://auth.truelayer.com/connect/token"
    API_URL = "https://api.truelayer.com/data/v1"

    def __init__(self, account: str, currency: str, settings: dict[str, Any]):
        super().__init__(account, currency, settings)
        if self.settings.get("sandbox"):
            self.TOKEN_URL = "https://auth.truelayer-sandbox.com/connect/token"
            self.API_URL = "https://api.truelayer-sandbox.com/data/v1"

    def _credentials(self) -> tuple[str, str]:
        client_id = os.getenv(
            self.settings.get("client_id_env", "TRUELAYER_CLIENT_ID"), ""
        )
        secret = os.getenv(
            self.settings.get("client_secret_env", "TRUELAYER_CLIENT_SECRET"), ""
        )
        if not client_id or not secret:
            raise ValueError(
                f"[{self.account}] set TRUELAYER_CLIENT_ID and "
                "TRUELAYER_CLIENT_SECRET in your environment"
            )
        return client_id, secret

    def validate(self) -> None:
        self._credentials()

    def _token(self) -> str:
        client_id, secret = self._credentials()
        response = requests.post(
            self.TOKEN_URL,
            data={
                "grant_type": "client_credentials",
                "client_id": client_id,
                "client_secret": secret,
                "scope": "accounts transactions",
            },
            timeout=30,
        )
        response.raise_for_status()
        return str(response.json()["access_token"])

    def _get(self, path: str, token: str, **params: Any) -> dict[str, Any]:
        response = requests.get(
            f"{self.API_URL}{path}",
            headers={"Authorization": f"Bearer {token}"},
            params=params or None,
            timeout=30,
        )
        response.raise_for_status()
        return response.json()

    def fetch(self) -> list[Transaction]:
        token = self._token()
        account_ids: list[str] = []
        configured = self.settings.get("account_id") or os.getenv(
            self.settings.get("account_id_env", ""), ""
        )
        if configured:
            account_ids = [str(configured)]
        else:
            for account in self._get("/accounts", token).get("results", []):
                account_ids.append(str(account["account_id"]))

        transactions: list[Transaction] = []
        for account_id in account_ids:
            cursor: str | None = None
            while True:
                params: dict[str, Any] = {}
                if cursor:
                    params["cursor"] = cursor
                payload = self._get(
                    f"/accounts/{account_id}/transactions", token, **params
                )
                for item in payload.get("results", []):
                    raw_amount = float(item.get("amount", 0) or 0)
                    transactions.append(
                        Transaction(
                            date=item.get("timestamp", "")[:10],
                            description=item.get("description", "")
                            or item.get("transaction_type", "Transaction"),
                            amount=-raw_amount,
                            currency=item.get("currency", "") or self.currency,
                            account=self.account,
                            source="truelayer",
                            raw=str(item),
                        )
                    )
                cursor = payload.get("next_cursor")
                if not cursor:
                    break
                time.sleep(0.2)
        return transactions
