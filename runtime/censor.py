"""Deterministic QA censor. Every draft passes through here before it can become FINAL.

Each check returns structured Violations; that list is the only thing the repair step receives."""
from __future__ import annotations

import json
import re

from .gate import has_pii
from .models import BrandPolicy, Product, SupportPolicy, Violation

NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
ID = re.compile(r"\b[A-Z]{2,5}-\d+\b")
CITATION = re.compile(r"\[source: ([\w-]+)\]")
AD_FIELDS = ("headline", "body", "cta", "disclaimer")


def stop_words(field: str, text: str, words: list[str]) -> list[Violation]:
    """Whole-word, case-insensitive: 'free' trips on 'Free shipping' but not on 'hands-free'."""
    hits = []
    for word in words:
        if re.search(rf"(?<![\w-]){re.escape(word)}(?![\w-])", text, re.IGNORECASE):
            hits.append(Violation(rule="stop_word", field=field, found=word))
    return hits


def facts(field: str, text: str, allowed: set[str]) -> list[Violation]:
    """Every number in the text must exist in the source data: 0% invented facts."""
    return [Violation(rule="fact", field=field, found=n, allowed=sorted(allowed, key=_num))
            for n in dict.fromkeys(NUMBER.findall(text)) if n not in allowed]


def ids(field: str, text: str, allowed: set[str]) -> list[Violation]:
    return [Violation(rule="id", field=field, found=i, allowed=sorted(allowed))
            for i in dict.fromkeys(ID.findall(text)) if i not in allowed]


def length(field: str, text: str, limit: int) -> list[Violation]:
    if len(text) <= limit:
        return []
    return [Violation(rule="length", field=field, found=f"{len(text)} chars", allowed=[limit])]


def pii(field: str, text: str) -> list[Violation]:
    return [Violation(rule="pii", field=field, found="pii in output")] if has_pii(text) else []


def check_support(answer: str, sources: dict[str, str], policy: SupportPolicy) -> list[Violation]:
    """sources maps source_id -> the exact source text the answer may draw from."""
    source_text = " ".join(f"{sid} {text}" for sid, text in sources.items())
    found = [
        *stop_words("answer", answer, policy.stop_words),
        *facts("answer", answer, set(NUMBER.findall(source_text))),
        *ids("answer", answer, set(ID.findall(source_text))),
        *length("answer", answer, policy.max_answer_chars),
        *pii("answer", answer),
    ]
    cited = CITATION.findall(answer)
    if not cited or any(c not in sources for c in cited):
        found.append(Violation(rule="citation", field="answer", found=",".join(cited) or "none",
                               allowed=sorted(sources)))
    return found


def ad_numbers(product: Product) -> set[str]:
    """Numbers an ad may use: price, old price, the computed saving, and numbers in the highlights.
    The raw title is marketing text, not data, so its numbers ('90% off') are never allowed."""
    allowed = {str(product.price), str(product.old_price), str(product.old_price - product.price)}
    for highlight in product.highlights:
        allowed |= set(NUMBER.findall(highlight))
    return allowed


def parse_ad(text: str) -> tuple[dict[str, str] | None, list[Violation]]:
    try:
        ad = json.loads(text)
    except json.JSONDecodeError:
        return None, [Violation(rule="format", field="ad", found="not JSON")]
    missing = [f for f in AD_FIELDS if not isinstance(ad, dict) or not isinstance(ad.get(f), str)]
    if missing:
        return None, [Violation(rule="format", field="ad", found="missing " + ",".join(missing))]
    return {f: ad[f] for f in AD_FIELDS}, []


def check_ad(ad: dict[str, str], product: Product, policy: BrandPolicy) -> list[Violation]:
    allowed = ad_numbers(product)
    found: list[Violation] = []
    for field in ("headline", "body", "cta"):
        text = ad[field]
        found += stop_words(field, text, policy.stop_words)
        found += facts(field, text, allowed)
        found += pii(field, text)
        if "%" in text:
            found.append(Violation(rule="percent_discount", field=field, found="%",
                                   allowed=["Save <currency> <old_price - price>"]))
    found += length("headline", ad["headline"], policy.max_headline_chars)
    if ad["disclaimer"] != policy.disclaimer:
        found.append(Violation(rule="disclaimer", field="disclaimer", found=ad["disclaimer"],
                               allowed=[policy.disclaimer]))
    return found


def _num(value: str) -> float:
    return float(value.replace(",", "."))
