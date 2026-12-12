"""Deterministic merchant-rule categorization (works without an API key)."""

from __future__ import annotations

import re
from typing import Iterable

from .models import Transaction

DEFAULT_RULES: list[tuple[str, str]] = [
    # Merchant-specific rules learned from real HSBC / Hang Seng exports.
    (r"tgtg|too good to go", "Groceries"),
    (r"morrisons|aldi|tesco|sainsbury|waitrose|asda|lidl|seoul.s mart|greggs|co-op|coop", "Groceries"),
    (r"wetherspoon|franco manca|boston tea party|rob(in|ert) hood pub|zaza bazaar|168 oriental|noahs|commercial rooms|llandogger|bristolsu|pho bristol|the boston", "Dining"),
    (r"flix|national express|dvsa|driver and vehicle|paybyphone|go south coast|first west of england|starbucks|uber|mtr|octopus", "Transport"),
    (r"county council|highland council|council tax", "Housing"),
    (r"aliexpress|tkm|tkmaxx|uniqlo|zara|ikea|paypal", "Shopping"),
    (r"eventim|cinema|theatre|steam|playstation", "Entertainment"),
    (r"greenbond|k1145|k1214|infrabond|corp evt payment sec", "Investment"),
    (r"credit interest|interest paid", "Income"),
    (r"cash in at", "Cash"),
    (r"payment - thank you|\bBP\b|\bOBP\b|internet transfer|to revolut|friend bp|to etoro", "Transfer"),
    (r"netflix|spotify|apple music|youtube premium|disney\+|hbo|prime video", "Subscriptions"),
    (r"icloud|google one|dropbox|adobe|microsoft 365|office 365|notion|chatgpt|openai", "Subscriptions"),
    (r"amazon prime|membership fee|subscription", "Subscriptions"),
    (r"salary|payroll|wages|employer| credited|interest paid|dividend", "Income"),
    (r"transfer|faster payment|bacs|remittance|between accounts|self transfer", "Transfer"),
    (r"rent|landlord|mortgage|management fee|building management", "Housing"),
    (r"electric|water|gas bill|utilit|pge|hong kong electric|clp|towngas|british gas|edf|octopus energy", "Utilities"),
    (r"internet|broadband|mobile bill|telecom|vodafone|bt group|pccw|hkcable|china mobile|3hk|csl", "Utilities"),
    (r"uber|grab|lyft|taxi|mtr|octopus|bus|train|rail|transport|parking|toll|fuel|petrol|shell|caltex|esso", "Transport"),
    (r"supermarket|market place|wellcome|parknshop|sainsbury|tesco|waitrose|asda|aldi|lidl|grocer|costco|hktvmall", "Groceries"),
    (r"restaurant|cafe|coffee|starbucks|mcdonald|kfc|pizza|bakery|food|deliveroo|uber eats|just eat|dining", "Dining"),
    (r"pharmacy|clinic|hospital|dental|doctor|medical|health|gym|fitness|yoga|insurance premium", "Health"),
    (r"amazon|taobao|jd\.com|hktv|uniqlo|zara|ikea|apple store|shop|store|retail", "Shopping"),
    (r"cinema|movie|theatre|netflix|game|steam|playstation|concert|book|education|course|tuition", "Entertainment"),
    (r"bank charge|service fee|annual fee|overdraft|late fee|fee|interest charged|transaction charge", "Fees"),
    (r"atm|cash withdrawal", "Cash"),
]


class Categorizer:
    def __init__(self, rules: Iterable[tuple[str, str]] | None = None):
        self.rules: list[tuple[re.Pattern[str], str]] = []
        for pattern, category in list(rules or []) + DEFAULT_RULES:
            try:
                self.rules.append((re.compile(pattern, re.IGNORECASE), category))
            except re.error:
                continue

    def category_for(self, description: str) -> str | None:
        text = (description or "").lower()
        for pattern, category in self.rules:
            if pattern.search(text):
                return category
        return None

    def apply(self, transactions: Iterable[Transaction]) -> int:
        """Assign a category to uncategorized transactions. Returns count changed."""
        changed = 0
        for tx in transactions:
            if tx.category and tx.category != "Uncategorized":
                continue
            category = self.category_for(tx.description)
            if category:
                tx.category = category
                changed += 1
        return changed
