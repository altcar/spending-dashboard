"""Free UK/EEA Open Banking adapter via Enable Banking 'restricted production'.

Enable Banking lets you access your OWN linked accounts for free (no contract,
no AISP licence): register an app, link your accounts once in their Control
Panel, and use an RSA-signed JWT for API calls.

Setup:
  1. Sign in at https://enablebanking.com/sign-in/ and register a PRODUCTION app.
  2. In the Control Panel, use "Activate by linking accounts" and link HSBC UK /
     Revolut. The app becomes Active in "Account Information Restricted" mode.
  3. Save the private key as e.g. secrets/enablebanking.key and set env vars:
       ENABLEBANKING_APP_ID=<application id>
       ENABLEBANKING_PRIVATE_KEY=/absolute/path/to/private.key
       ENABLEBANKING_REDIRECT_URL=https://example.org/callback  (must match app)
  4. Run the one-time consent flow:
       python -m spending_tracker.cli auth --provider enablebanking \
           --aspsp "HSBC UK" --country GB --label "HSBC UK"
  5. Use adapter: enablebanking with settings.session: "HSBC UK".

Amounts follow ISO 20022: positive = money IN. We convert to our convention
(positive = money OUT).
"""

from __future__ import annotations

import base64
import json
import logging
import os
import time
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import requests

from ..models import Transaction
from .base import BaseAdapter

log = logging.getLogger(__name__)

API = "https://api.enablebanking.com"


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def credentials() -> tuple[str, Path]:
    app_id = os.getenv("ENABLEBANKING_APP_ID", "")
    key_path = os.getenv("ENABLEBANKING_PRIVATE_KEY", "")
    if not app_id or not key_path:
        raise ValueError(
            "set ENABLEBANKING_APP_ID and ENABLEBANKING_PRIVATE_KEY (path to the RSA key)"
        )
    path = Path(key_path).expanduser().resolve()
    if not path.exists():
        raise FileNotFoundError(f"Enable Banking private key not found: {path}")
    return app_id, path


def make_jwt(app_id: str, key_path: Path) -> str:
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    key = serialization.load_pem_private_key(key_path.read_bytes(), password=None)
    now = int(time.time())
    header = {"typ": "JWT", "alg": "RS256", "kid": app_id}
    payload = {
        "iss": "enablebanking.com",
        "aud": "api.enablebanking.com",
        "iat": now,
        "exp": now + 3600,
    }
    signing_input = ".".join(
        _b64(json.dumps(part, separators=(",", ":")).encode()) for part in (header, payload)
    )
    signature = key.sign(signing_input.encode(), padding.PKCS1v15(), hashes.SHA256())
    return f"{signing_input}.{_b64(signature)}"


def request(method: str, path: str, **kwargs: Any) -> dict[str, Any]:
    app_id, key_path = credentials()
    response = requests.request(
        method,
        f"{API}{path}",
        headers={"Authorization": f"Bearer {make_jwt(app_id, key_path)}"},
        timeout=60,
        **kwargs,
    )
    response.raise_for_status()
    return response.json() if response.content else {}


def sessions_path(config: Any) -> Path:
    configured = getattr(config, "sessions_path", "") or os.getenv("ENABLEBANKING_SESSIONS")
    if configured:
        return Path(configured).expanduser().resolve()
    return Path(getattr(config, "base_dir", Path.cwd())) / "data" / "enablebanking_sessions.json"


def load_sessions(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def list_aspsps(country: str = "GB") -> list[str]:
    data = request("GET", "/aspsps", params={"country": country})
    return sorted(
        {str(item.get("name", "")) for item in data.get("aspsps", []) if item.get("name")}
    )


def authorize(config: Any, aspsp: str, country: str, label: str, do_list: bool = False) -> None:
    if do_list:
        names = list_aspsps(country)
        print(f"ASPSPs in {country} ({len(names)}):")
        for name in names:
            print(f"  {name}")
        return
    if not aspsp or not country:
        raise ValueError("provide --aspsp and --country (use --list-banks to see options)")

    valid_until = (datetime.now(timezone.utc) + timedelta(days=90)).isoformat()
    redirect_url = os.getenv("ENABLEBANKING_REDIRECT_URL", "https://example.org/callback")
    data = request(
        "POST",
        "/auth",
        json={
            "access": {"valid_until": valid_until},
            "aspsp": {"name": aspsp, "country": country.upper()},
            "state": str(uuid.uuid4()),
            "redirect_url": redirect_url,
            "psu_type": "personal",
        },
    )
    url = data.get("url", "")
    print(f"\nOpen this URL, approve access at your bank, then paste the callback URL:\n{url}\n")
    answer = input("Callback URL (or just the code): ").strip()
    code = parse_qs(urlparse(answer).query).get("code", [answer])[0]
    if not code:
        raise ValueError("no authorization code found in your answer")

    session = request("POST", "/sessions", json={"code": code})
    accounts = session.get("accounts", [])
    store = load_sessions(sessions_path(config))
    store[label or aspsp] = {
        "session_id": session.get("session_id"),
        "account_uids": [a["uid"] for a in accounts if a.get("uid")],
        "aspsp": aspsp,
        "country": country.upper(),
        "authorized_at": datetime.now(timezone.utc).isoformat(),
    }
    path = sessions_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(store, indent=2), encoding="utf-8")
    print(f"Saved session '{label or aspsp}' with {len(accounts)} account(s) to {path}")
    for account in accounts:
        print(f"  uid={account.get('uid')}  {account.get('name', '')} {account.get('currency', '')}")


class EnableBankingAdapter(BaseAdapter):
    def validate(self) -> None:
        credentials()

    def _session(self) -> dict[str, Any]:
        label = self.settings.get("session") or self.account
        sessions = load_sessions(sessions_path(self._config))
        info = sessions.get(label)
        if not info or not info.get("session_id"):
            raise ValueError(
                f"[{self.account}] no Enable Banking session '{label}'. "
                "Run: python -m spending_tracker.cli auth --provider enablebanking "
                f"--aspsp '<bank>' --country GB --label '{label}'"
            )
        return info

    def fetch(self) -> list[Transaction]:
        self.validate()
        info = self._session()
        session_id = info["session_id"]
        status = request("GET", f"/sessions/{session_id}").get("status")
        if status != "AUTHORIZED":
            raise ValueError(
                f"[{self.account}] session status is {status}; re-run the auth command"
            )

        configured_uids = self.settings.get("account_uids") or []
        uids = [u for u in info.get("account_uids", []) if not configured_uids or u in configured_uids]
        start = (
            date.today() - timedelta(days=int(self.settings.get("lookback_days", 730)))
        ).isoformat()

        transactions: list[Transaction] = []
        for uid in uids:
            continuation: str | None = None
            while True:
                params: dict[str, Any] = {"date_from": start}
                if continuation:
                    params["continuation_key"] = continuation
                payload = request("GET", f"/accounts/{uid}/transactions", params=params)
                for item in payload.get("transactions", []):
                    tx = self._convert(item)
                    if tx:
                        transactions.append(tx)
                continuation = payload.get("continuation_key")
                if not continuation:
                    break
        return transactions

    def _convert(self, item: dict[str, Any]) -> Transaction | None:
        try:
            amount_info = item.get("transaction_amount") or {}
            raw_amount = float(amount_info.get("amount", 0) or 0)
            indicator = str(item.get("credit_debit_indicator") or "").upper()
            if indicator == "DBIT":
                amount = abs(raw_amount)
            elif indicator == "CRDT":
                amount = -abs(raw_amount)
            else:
                amount = -raw_amount

            description = " ".join(
                str(line) for line in (item.get("remittance_information") or []) if line
            )
            if not description:
                party = item.get("creditor") or item.get("debtor") or {}
                description = str(party.get("name", "")) if isinstance(party, dict) else ""
            if not description:
                code = item.get("bank_transaction_code") or {}
                description = str(code.get("description", "")) if isinstance(code, dict) else ""
            if not description:
                description = "Transaction"

            booking = item.get("booking_date") or item.get("transaction_date") or item.get("value_date")
            if not booking:
                return None
            return Transaction(
                date=str(booking)[:10],
                description=description,
                amount=amount,
                currency=str(amount_info.get("currency", "") or self.currency).upper(),
                account=self.account,
                source="enablebanking",
                raw=json.dumps(item, ensure_ascii=False),
            )
        except (ValueError, TypeError) as exc:
            log.warning("skipping Enable Banking transaction: %s", exc)
            return None

    def _config(self) -> Any:
        # Attached by build_adapter so we can find the sessions file.
        return getattr(self, "_cfg", None)
