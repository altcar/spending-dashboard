"""Optional LLM pass: categorization + a plain-language statement review.

Uses any OpenAI-compatible /chat/completions endpoint (OpenAI, Groq, Together,
Ollama, etc.). Fully optional - everything falls back to deterministic rules.
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import requests

from .models import Transaction

log = logging.getLogger(__name__)

CATEGORIES = [
    "Groceries", "Dining", "Transport", "Utilities", "Housing", "Subscriptions",
    "Shopping", "Health", "Entertainment", "Education", "Travel", "Fees",
    "Cash", "Transfer", "Income", "Investment", "Other",
]


def _strip_fences(text: str) -> str:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    return text.strip()


class AiAnalyzer:
    def __init__(self, config: dict[str, Any]):
        self.config = config
        self.model = str(config.get("model", "gpt-4o-mini"))
        self.base_url = str(config.get("base_url", "https://api.openai.com/v1")).rstrip("/")
        self.api_key = os.getenv(str(config.get("api_key_env", "OPENAI_API_KEY")), "")

    @property
    def available(self) -> bool:
        return bool(self.api_key) and bool(self.config.get("enabled"))

    def _chat(self, messages: list[dict[str, str]], max_tokens: int = 2000) -> str:
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": 0,
            "max_tokens": max_tokens,
        }
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        url = f"{self.base_url}/chat/completions"
        try:
            response = requests.post(
                url,
                headers=headers,
                json={**payload, "response_format": {"type": "json_object"}},
                timeout=120,
            )
            if response.status_code == 400:
                response = requests.post(url, headers=headers, json=payload, timeout=120)
            response.raise_for_status()
            return str(response.json()["choices"][0]["message"]["content"])
        except Exception as exc:  # network, auth, model errors -> never break the export
            log.warning("AI request failed: %s", exc)
            return ""

    def categorize(self, transactions: list[Transaction]) -> dict[str, str]:
        if not transactions or not self.available:
            return {}
        examples = [
            {"id": tx.id, "description": tx.description, "amount": round(tx.amount, 2)}
            for tx in transactions[:400]
        ]
        prompt = (
            "You categorize bank transactions. Valid categories: "
            + ", ".join(CATEGORIES)
            + ". Return ONLY JSON of the form {\"id\": \"category\"} using exactly "
            "the ids provided. Do not invent ids or categories. Amounts are positive "
            "for money spent and negative for money received.\n\n"
            + json.dumps(examples, ensure_ascii=False)
        )
        content = self._chat(
            [{"role": "user", "content": prompt}], max_tokens=min(4000, 20 * len(examples))
        )
        if not content:
            return {}
        try:
            parsed = json.loads(_strip_fences(content))
        except json.JSONDecodeError:
            log.warning("AI returned invalid JSON for categorization")
            return {}
        valid = {tx.id for tx in transactions}
        return {
            str(k): str(v)
            for k, v in parsed.items()
            if k in valid and str(v) in CATEGORIES
        }

    def summarize(
        self,
        monthly: list[dict[str, Any]],
        categories: list[dict[str, Any]],
        recurring: list[dict[str, Any]],
        anomalies: list[dict[str, Any]],
    ) -> str:
        if not self.available:
            return ""
        context = json.dumps(
            {
                "monthly": monthly,
                "categories": categories,
                "recurring": recurring,
                "anomalies": anomalies[:30],
            },
            ensure_ascii=False,
        )[:12000]
        prompt = (
            "You are a careful personal-finance assistant reviewing a bank statement "
            "summary. Write a short, direct review (5-8 lines) covering: spending trend, "
            "top categories, recurring commitments, and anything suspicious. Be specific "
            "with numbers. Return ONLY JSON: {\"summary\": \"your review\"}.\n\n"
            + context
        )
        content = self._chat([{"role": "user", "content": prompt}], max_tokens=900)
        if not content:
            return ""
        try:
            return str(json.loads(_strip_fences(content)).get("summary", "")).strip()
        except json.JSONDecodeError:
            return content.strip()


class OpenCodeAiAnalyzer:
    """Free AI pass via the local `opencode run` CLI (e.g. Iceman Contributor Free).

    No API key or extra dependency needed. Falls back silently to the rule-based
    pipeline if the CLI is unavailable or a call fails.
    """

    def __init__(self, config: dict[str, Any]):
        self.config = config
        self.model = str(
            config.get("model") or "opencode-go/iceman-contributor-free"
        )
        self.cli = str(config.get("cli_path") or "opencode")
        self.binary = shutil.which(self.cli) or (
            self.cli if Path(self.cli).exists() else ""
        )

    @property
    def available(self) -> bool:
        return bool(self.binary) and bool(self.config.get("enabled"))

    def _ask(self, prompt: str) -> str:
        if not self.available:
            return ""
        try:
            result = subprocess.run(
                [self.binary, "run", "-m", self.model, "--format", "json",
                 "--", prompt[:16000]],
                capture_output=True,
                text=True,
                timeout=180,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            log.warning("OpenCode AI call failed: %s", exc)
            return ""
        texts = []
        for line in result.stdout.splitlines():
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event.get("type") == "text":
                texts.append(str((event.get("part") or {}).get("text", "")))
        if not texts and result.stdout.strip():
            texts.append(result.stdout.strip())
        return "".join(texts).strip()

    def categorize(self, transactions: list[Transaction]) -> dict[str, str]:
        if not transactions or not self.available:
            return {}
        examples = [
            {"id": tx.id, "description": tx.description, "amount": round(tx.amount, 2)}
            for tx in transactions[:300]
        ]
        prompt = (
            "Categorize each bank transaction into exactly one of: "
            + ", ".join(CATEGORIES)
            + ". Return ONLY a JSON object mapping id to category, using only the "
            "ids provided. Positive amounts are spending; negative are income.\n\n"
            + json.dumps(examples, ensure_ascii=False)
        )
        content = self._ask(prompt)
        if not content:
            return {}
        try:
            parsed = json.loads(_strip_fences(content))
        except json.JSONDecodeError:
            return {}
        valid = {tx.id for tx in transactions}
        return {
            str(k): str(v)
            for k, v in parsed.items()
            if k in valid and str(v) in CATEGORIES
        }

    def summarize(
        self,
        monthly: list[dict[str, Any]],
        categories: list[dict[str, Any]],
        recurring: list[dict[str, Any]],
        anomalies: list[dict[str, Any]],
        base_summary: str = "",
    ) -> str:
        if not self.available:
            return ""
        if base_summary:
            prompt = (
                "Rewrite the following verified bank-statement summary in natural, "
                "readable English. PRESERVE EVERY NUMBER AND CURRENCY EXACTLY AS "
                "WRITTEN. Do not recalculate, round, drop digits, or add new facts. "
                "Return ONLY JSON: {\"summary\": \"your rewrite\"}.\n\n"
                + base_summary
            )
            content = self._ask(prompt)
            if not content:
                return ""
            try:
                return str(json.loads(_strip_fences(content)).get("summary", "")).strip()
            except json.JSONDecodeError:
                return content.strip()
        context = json.dumps(
            {
                "monthly": monthly,
                "categories": categories,
                "recurring": recurring,
                "anomalies": anomalies[:30],
            },
            ensure_ascii=False,
        )[:12000]
        prompt = (
            "You are a careful personal-finance assistant. Review this statement "
            "summary and write 5-8 direct lines covering spending trend, top "
            "categories, recurring commitments, and anything suspicious. Use the "
            "exact numbers given; do not invent amounts, dates or frequencies. "
            "Currencies are kept separate. Cross-account duplicate flags mean the "
            "same merchant/date/amount appeared on two accounts. Return ONLY "
            "JSON: {\"summary\": \"your review\"}.\n\n"
            + context
        )
        content = self._ask(prompt)
        if not content:
            return ""
        try:
            return str(json.loads(_strip_fences(content)).get("summary", "")).strip()
        except json.JSONDecodeError:
            return content.strip()
