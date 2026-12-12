"""Hang Seng HK Open Banking adapter (Account Information - Personal, v1.0).

Built for a single developer connecting their OWN account - there is no
multi-user/app-store machinery here.

The adapter is discovery-driven: it reads the well-known document at runtime,
so the same code works against the sandbox and production by changing
HANGSENG_ENV / settings.environment.

Required environment variables (keep keys/certs in local files, never in git):
  HANGSENG_CLIENT_ID        from Dev Hub / DCR
  HANGSENG_KID              from Dev Hub / DCR
  HANGSENG_PRIVATE_KEY      path to the signing private key (PEM)
  HANGSENG_TRANSPORT_CERT   path to the transport (mTLS) certificate
  HANGSENG_TRANSPORT_KEY    path to the transport private key
  HANGSENG_REDIRECT_URI     must match the software statement, e.g.
                            http://localhost:8765/callback
Optional:
  HANGSENG_ENV=sandbox|production (default sandbox)
  HANGSENG_SCOPES="openid accounts"
  HANGSENG_JWS_ISS            iss used in x-jws-signature
  HANGSENG_SIGN_REQUESTS=0    disable detached x-jws-signature if not required

One-time consent:
  python -m spending_tracker.cli auth --provider hangseng --label "Hang Seng HK"
Then:
  adapter: hangseng, settings: {session: "Hang Seng HK"}
"""

from __future__ import annotations

import base64
import json
import logging
import os
import time
import uuid
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

import requests

from ..models import Transaction
from .base import BaseAdapter

log = logging.getLogger(__name__)

DISCOVERY = {
    "sandbox": "https://sandbox.ob.hangseng.com/.well-known/openid-configuration",
    "production": "https://api.ob.hangseng.com/.well-known/openid-configuration",
}


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _sign_ps256(private_key: Any, signing_input: bytes) -> str:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding

    signature = private_key.sign(
        signing_input,
        padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.MAX_LENGTH),
        hashes.SHA256(),
    )
    return _b64(signature)


def _load_key(path: str) -> Any:
    from cryptography.hazmat.primitives import serialization

    return serialization.load_pem_private_key(Path(path).expanduser().read_bytes(), password=None)


def _env(name: str, settings: dict[str, Any], default: str = "") -> str:
    return str(os.getenv(name, settings.get(name.lower(), default) or default))


def _settings_for(label: str, config: Any) -> dict[str, Any]:
    config_path = Path(getattr(config, "base_dir", Path.cwd())) / "config.yaml"
    if config_path.exists():
        import yaml
        raw = yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}
        for account in raw.get("accounts", []):
            if account.get("name") == label or account.get("settings", {}).get("session") == label:
                return dict(account.get("settings") or {})
    return {}


def _store_path(config: Any) -> Path:
    configured = os.getenv("HANGSENG_TOKENS")
    if configured:
        return Path(configured).expanduser().resolve()
    return Path(getattr(config, "base_dir", Path.cwd())) / "data" / "hangseng_tokens.json"


def _load_store(config: Any) -> dict[str, Any]:
    path = _store_path(config)
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _save_store(config: Any, store: dict[str, Any]) -> Path:
    path = _store_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(store, indent=2), encoding="utf-8")
    return path


def discovery(settings: dict[str, Any]) -> dict[str, Any]:
    environment = _env("HANGSENG_ENV", settings, "sandbox").lower()
    url = settings.get("discovery_url") or DISCOVERY.get(environment, DISCOVERY["sandbox"])
    response = requests.get(url, timeout=30)
    response.raise_for_status()
    return response.json()


def client_assertion(settings: dict[str, Any], audience: str) -> str:
    client_id = _env("HANGSENG_CLIENT_ID", settings)
    kid = _env("HANGSENG_KID", settings)
    key = _load_key(_env("HANGSENG_PRIVATE_KEY", settings))
    now = int(time.time())
    header = {"alg": "PS256", "typ": "JWT", "kid": kid}
    payload = {
        "iss": client_id,
        "sub": client_id,
        "aud": audience,
        "iat": now,
        "exp": now + 300,
        "jti": str(uuid.uuid4()),
    }
    signing_input = ".".join(
        _b64(json.dumps(p, separators=(",", ":")).encode()) for p in (header, payload)
    )
    return f"{signing_input}.{_sign_ps256(key, signing_input.encode())}"


def _mtls(settings: dict[str, Any]) -> tuple[str, str] | None:
    cert = _env("HANGSENG_TRANSPORT_CERT", settings)
    key = _env("HANGSENG_TRANSPORT_KEY", settings)
    if not cert or not key:
        return None
    return (str(Path(cert).expanduser()), str(Path(key).expanduser()))


def _jws_signature(settings: dict[str, Any], body: str) -> str:
    """Detached JWS for x-jws-signature, signed with the encipherment key."""
    kid = _env("HANGSENG_KID", settings)
    header: dict[str, Any] = {"alg": "PS256", "kid": kid, "b64": False, "crit": ["b64"]}
    issuer = _env("HANGSENG_JWS_ISS", settings)
    if issuer:
        header["iss"] = issuer
    encoded_header = _b64(json.dumps(header, separators=(",", ":")).encode())
    signing_input = f"{encoded_header}.{body}".encode()
    key = _load_key(_env("HANGSENG_PRIVATE_KEY", settings))
    return f"{encoded_header}..{_sign_ps256(key, signing_input)}"


def _request(
    settings: dict[str, Any], method: str, url: str, token: str = "",
    body: dict[str, Any] | None = None, params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    headers = {"Accept": "application/json"}
    body_text = ""
    if body is not None:
        body_text = json.dumps(body, separators=(",", ":"))
        headers["Content-Type"] = "application/json"
        if _env("HANGSENG_SIGN_REQUESTS", settings, "1") != "0":
            headers["x-jws-signature"] = _jws_signature(settings, body_text)
    if token:
        headers["Authorization"] = f"Bearer {token}"
    response = requests.request(
        method, url, headers=headers, data=body_text or None, params=params,
        cert=_mtls(settings), timeout=60,
    )
    response.raise_for_status()
    return response.json() if response.content else {}


def token_request(settings: dict[str, Any], discovery_doc: dict[str, Any], **extra: Any) -> dict[str, Any]:
    token_endpoint = discovery_doc["token_endpoint"]
    payload = {
        "grant_type": extra.pop("grant_type"),
        "client_id": _env("HANGSENG_CLIENT_ID", settings),
        "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
        "client_assertion": client_assertion(settings, token_endpoint),
        **extra,
    }
    return _request(settings, "POST", token_endpoint, body=payload)


def authorize(config: Any, label: str, consent_file: str = "", settings: dict[str, Any] | None = None) -> None:
    """One-time own-account consent. Prints a URL; paste the redirect URL back."""
    settings = dict(settings or _settings_for(label, config))
    doc = discovery(settings)
    client_id = _env("HANGSENG_CLIENT_ID", settings)
    redirect_uri = _env("HANGSENG_REDIRECT_URI", settings)

    consent_body: dict[str, Any]
    if consent_file and Path(consent_file).exists():
        consent_body = json.loads(Path(consent_file).read_text(encoding="utf-8"))
    else:
        consent_body = {
            "Data": {
                "Permissions": [
                    "ReadAccountsDetail", "ReadBalances", "ReadTransactionsDetail",
                    "ReadTransactionsCredits", "ReadTransactionsDebits",
                ]
            }
        }
    accounts_path = settings.get("account_consents_path", "/open-banking/v1.0/aisp/account-consents")
    base = str(doc.get("issuer", "")).rstrip("/")
    initial = token_request(settings, doc, grant_type="client_credentials",
                            scope=_env("HANGSENG_SCOPES", settings, "openid accounts"))
    consent = _request(settings, "POST", f"{base}{accounts_path}",
                       token=initial["access_token"], body=consent_body)
    consent_id = (consent.get("Data") or {}).get("ConsentId") or consent.get("ConsentId")
    if not consent_id:
        raise ValueError(f"no ConsentId in response: {consent}")
    print(f"Created consent {consent_id}")

    auth_endpoint = doc["authorization_endpoint"]
    now = int(time.time())
    claims: dict[str, Any] = {
        "id_token": {
            "openbanking_intent_id": {"value": consent_id, "essential": True},
            "acr": {"values": ["urn:openbanking:psd2:sca"], "essential": True},
        }
    }
    request_object = {
        "aud": auth_endpoint,
        "iss": client_id,
        "client_id": client_id,
        "exp": now + 300,
        "iat": now,
        "scope": _env("HANGSENG_SCOPES", settings, "openid accounts"),
        "response_type": "code id_token",
        "redirect_uri": redirect_uri,
        "state": str(uuid.uuid4()),
        "nonce": str(uuid.uuid4()),
        "claims": claims,
    }
    key = _load_key(_env("HANGSENG_PRIVATE_KEY", settings))
    header = {"alg": "PS256", "typ": "JWT", "kid": _env("HANGSENG_KID", settings)}
    signing_input = ".".join(
        _b64(json.dumps(p, separators=(",", ":")).encode()) for p in (header, request_object)
    )
    jwt = f"{signing_input}.{_sign_ps256(key, signing_input.encode())}"
    query = {
        "client_id": client_id,
        "response_type": "code id_token",
        "scope": _env("HANGSENG_SCOPES", settings, "openid accounts"),
        "redirect_uri": redirect_uri,
        "state": request_object["state"],
        "nonce": request_object["nonce"],
        "request": jwt,
    }
    url = f"{auth_endpoint}?{urlencode(query)}"
    print(f"\nOpen this URL, approve at Hang Seng (sandbox: customer12 / 123456),\n"
          f"then paste the full redirect URL here:\n{url}\n")
    answer = input("Redirect URL: ").strip()
    parsed = parse_qs(urlparse(answer).query)
    code = parsed.get("code", [answer])[0]
    if not code or answer.startswith("http"):
        raise ValueError("no 'code' parameter found in the redirect URL")

    tokens = token_request(
        settings, doc, grant_type="authorization_code", code=code, redirect_uri=redirect_uri,
    )
    store = _load_store(config)
    store[label] = {
        **tokens,
        "obtained_at": int(time.time()),
        "consent_id": consent_id,
    }
    print(f"Saved tokens for '{label}' to {_save_store(config, store)}")


class HangSengAdapter(BaseAdapter):
    def validate(self) -> None:
        for name in ("HANGSENG_CLIENT_ID", "HANGSENG_KID", "HANGSENG_PRIVATE_KEY"):
            if not os.getenv(name):
                raise ValueError(f"[{self.account}] missing environment variable {name}")

    def _tokens(self, settings: dict[str, Any], doc: dict[str, Any]) -> dict[str, Any]:
        label = settings.get("session") or self.account
        store = _load_store(self._cfg)
        info = store.get(label)
        if not info:
            raise ValueError(
                f"[{self.account}] no consent yet. Run: python -m spending_tracker.cli "
                f"auth --provider hangseng --label '{label}'"
            )
        expires = int(info.get("obtained_at", 0)) + int(info.get("expires_in", 300))
        if time.time() < expires - 60:
            return info
        if not info.get("refresh_token"):
            raise ValueError(f"[{self.account}] token expired; re-run the auth command")
        refreshed = token_request(
            settings, doc, grant_type="refresh_token",
            refresh_token=info["refresh_token"],
            scope=_env("HANGSENG_SCOPES", settings, "openid accounts"),
        )
        info.update(refreshed)
        info["obtained_at"] = int(time.time())
        store[label] = info
        _save_store(self._cfg, store)
        return info

    def fetch(self) -> list[Transaction]:
        self.validate()
        settings = dict(self.settings)
        doc = discovery(settings)
        token = self._tokens(settings, doc)["access_token"]
        base = str(doc.get("issuer", "")).rstrip("/")
        accounts_path = settings.get("accounts_path", "/open-banking/v1.0/aisp/accounts")
        transactions_path = settings.get(
            "transactions_path", "/open-banking/v1.0/aisp/accounts/{account_id}/transactions"
        )

        accounts_response = _request(settings, "GET", f"{base}{accounts_path}", token=token)
        accounts = (accounts_response.get("Data") or {}).get("Account", [])
        start = date.today() - timedelta(days=int(settings.get("lookback_days", 730)))
        end = date.today()

        transactions: list[Transaction] = []
        for account in accounts:
            account_id = account.get("AccountId")
            if not account_id:
                continue
            url = f"{base}{transactions_path.format(account_id=account_id)}"
            params: dict[str, Any] = {
                "fromBookingDateTime": start.isoformat(),
                "toBookingDateTime": end.isoformat(),
            }
            seen: set[str] = set()
            for _ in range(100):  # pagination guard
                if url in seen:
                    break
                seen.add(url)
                payload = _request(settings, "GET", url, token=token, params=params)
                data = payload.get("Data") or {}
                for item in data.get("Transaction", []):
                    tx = self._convert(item, account)
                    if tx:
                        transactions.append(tx)
                links = payload.get("Links") or {}
                next_url = links.get("Next") or links.get("next")
                if not next_url:
                    break
                url = next_url if str(next_url).startswith("http") else f"{base}{next_url}"
                params = {}  # pagination URL carries its own query
        return transactions

    def _convert(self, item: dict[str, Any], account: dict[str, Any]) -> Transaction | None:
        try:
            amount_block = item.get("Amount") or {}
            raw = abs(float(amount_block.get("Amount", 0) or 0))
            indicator = str(item.get("CreditDebitIndicator", "")).upper()
            amount = raw if indicator == "DBIT" else (-raw if indicator == "CRDT" else 0.0)
            description = (
                item.get("TransactionInformation")
                or item.get("MerchantName")
                or item.get("TransactionReference")
                or "Transaction"
            )
            booking = item.get("BookingDateTime") or item.get("ValueDateTime")
            if not booking:
                return None
            return Transaction(
                date=str(booking)[:10],
                description=str(description),
                amount=amount,
                currency=str(amount_block.get("Currency", "") or account.get("Currency", "") or "HKD").upper(),
                account=self.account,
                source="hangseng",
                raw=json.dumps(item, ensure_ascii=False),
            )
        except (ValueError, TypeError) as exc:
            log.warning("skipping Hang Seng transaction: %s", exc)
            return None

    @property
    def _cfg(self) -> Any:
        return getattr(self, "_hangseng_cfg", None)

    @_cfg.setter
    def _cfg(self, value: Any) -> None:
        self._hangseng_cfg = value
