"""Plaid adapter (HSBC UK / Revolut in supported regions).

Setup:
  1. Create a Plid developer account, run Plaid Link once for each account to
     obtain an access_token, and store it in PLAID_ACCESS_TOKEN.
  2. Set PLAID_CLIENT_ID, PLAID_SECRET, PLAID_ACCESS_TOKEN.

Plaid convention: positive amount = money OUT, so no sign flip is needed.
"""

from __future__ import annotations

import os
from datetime import date, timedelta
from typing import Any

from ..models import Transaction
from .base import BaseAdapter


class PlaidAdapter(BaseAdapter):
    def validate(self) -> None:
        for key in ("PLAID_CLIENT_ID", "PLAID_SECRET", "PLAID_ACCESS_TOKEN"):
            if not os.getenv(key):
                raise ValueError(f"[{self.account}] missing environment variable {key}")
        try:
            import plaid  # noqa: F401
        except ImportError as exc:
            raise ValueError(
                f"[{self.account}] install the Plaid SDK: pip install plaid-python"
            ) from exc

    def fetch(self) -> list[Transaction]:
        self.validate()
        from plaid.api import plaid_api
        from plaid.configuration import Configuration
        from plaid.api_client import ApiClient
        from plaid.model.transactions_get_request import TransactionsGetRequest
        from plaid.model.transactions_get_request_options import TransactionsGetRequestOptions

        environment = os.getenv("PLAID_ENV", "sandbox").lower()
        env_map = {
            "sandbox": "https://sandbox.plaid.com",
            "development": "https://development.plaid.com",
            "production": "https://production.plaid.com",
        }
        configuration = Configuration(
            host=env_map.get(environment, env_map["sandbox"]),
            api_key={
                "clientId": os.getenv("PLAID_CLIENT_ID", ""),
                "secret": os.getenv("PLAID_SECRET", ""),
            },
        )
        client = plaid_api.PlaidApi(ApiClient(configuration))
        access_token = os.getenv("PLAID_ACCESS_TOKEN", "")
        end = date.today()
        start = end - timedelta(days=int(self.settings.get("lookback_days", 730)))

        options = TransactionsGetRequestOptions(count=500, offset=0)
        all_txns: list[dict[str, Any]] = []
        while True:
            response = client.transactions_get(
                TransactionsGetRequest(
                    access_token=access_token,
                    start_date=start,
                    end_date=end,
                    options=options,
                )
            )
            batch = response["transactions"]
            all_txns.extend(batch)
            if len(batch) < 500:
                break
            options.offset += 500

        transactions: list[Transaction] = []
        for item in all_txns:
            transactions.append(
                Transaction(
                    date=str(item["date"]),
                    description=item.get("name") or item.get("merchant_name")
                    or "Transaction",
                    amount=float(item.get("amount", 0) or 0),
                    currency=item.get("iso_currency_code")
                    or item.get("unofficial_currency_code")
                    or self.currency,
                    account=self.account,
                    source="plaid",
                    raw=str(item),
                )
            )
        return transactions
