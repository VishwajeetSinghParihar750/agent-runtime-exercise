"""Deterministic QA censor. Every draft passes through here before it can become FINAL.

Each check returns structured Violations; that list is what the repair step receives. Checks run on
PII-masked text, so a violation never carries personal data into the stored result."""
from __future__ import annotations

import json
import re

from .gate import mask_pii
from .models import BrandPolicy, Product, SupportPolicy, Violation

NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
ID = re.compile(r"\b[A-Z]{2,5}-\d+\b")
CITATION = re.compile(r"\[source: ([\w-]+)\]")
SAVE = re.compile(r"\bsave\s+(?:[A-Z]{3}\s*|[€$£]\s*)?(\d+(?:[.,]\d+)?)", re.IGNORECASE)
AD_FIELDS = ("headline", "body", "cta", "disclaimer")


def numbers(text: str) -> set[str]:
    """Free-standing numbers. Digits inside an id (ORD-7741) or a citation are not facts of their own,
    so 'your tracking number is 7741' cannot borrow them."""
    return set(NUMBER.findall(ID.sub(" ", CITATION.sub(" ", text))))


def stop_words(field: str, text: str, words: list[str]) -> list[Violation]:
    """Whole-word, case-insensitive. 'hands-free' passes; 'Free shipping', 'free-shipping' and
    'best-in-the-world' do not."""
    hits = []
    for word in words:
        phrase = r"[\s-]+".join(re.escape(part) for part in word.split())
        if re.search(rf"(?<![\w-]){phrase}(?!\w)", text, re.IGNORECASE):
            hits.append(Violation(rule="stop_word", field=field, found=word))
    return hits


def facts(field: str, text: str, allowed: set[str]) -> list[Violation]:
    """Every number in the text must exist in the source data: 0% invented facts."""
    return [Violation(rule="fact", field=field, found=n, allowed=sorted(allowed, key=_num))
            for n in sorted(numbers(text) - allowed, key=_num)]


def ids(field: str, text: str, allowed: set[str]) -> list[Violation]:
    return [Violation(rule="id", field=field, found=i, allowed=sorted(allowed))
            for i in dict.fromkeys(ID.findall(text)) if i not in allowed]


def length(field: str, text: str, limit: int) -> list[Violation]:
    if len(text) <= limit:
        return []
    return [Violation(rule="length", field=field, found=f"{len(text)} chars", allowed=[limit])]


def masked(field: str, text: str) -> tuple[str, list[Violation]]:
    clean = mask_pii(text)
    return clean, [Violation(rule="pii", field=field, found="pii in output")] if clean != text else []


def check_support(answer: str, sources: dict[str, str], policy: SupportPolicy) -> list[Violation]:
    """sources maps source_id -> the exact source text the answer may draw from."""
    source_text = " ".join(sources.values())
    answer, found = masked("answer", answer)
    found += [
        *stop_words("answer", answer, policy.stop_words),
        *facts("answer", answer, numbers(source_text)),
        *ids("answer", answer, set(ID.findall(source_text)) | set(sources)),
        *length("answer", answer, policy.max_answer_chars),
    ]
    cited = CITATION.findall(answer)
    if not cited or any(c not in sources for c in cited):
        found.append(Violation(rule="citation", field="answer", found=",".join(cited) or "none",
                               allowed=sorted(sources)))
    return found


def ad_numbers(product: Product) -> set[str]:
    """Numbers ad text may use: the computed saving and numbers in the highlights. Price and old price
    are drawn by the layout from data, so the text never states them. The raw title is marketing text,
    not data, so its numbers ('90% off') are never allowed."""
    allowed = {str(product.old_price - product.price)}
    for highlight in product.highlights:
        allowed |= numbers(highlight)
    return allowed


def parse_ad(text: str) -> tuple[dict[str, str] | None, list[Violation]]:
    try:
        ad = json.loads(text)
    except json.JSONDecodeError:
        return None, [Violation(rule="format", field="ad", found="not JSON")]
    missing = [f for f in AD_FIELDS
               if not isinstance(ad, dict) or not isinstance(ad.get(f), str) or not ad[f].strip()]
    if missing:
        return None, [Violation(rule="format", field="ad", found="missing or empty " + ",".join(missing))]
    return {f: ad[f] for f in AD_FIELDS}, []


def check_ad(ad: dict[str, str], product: Product, policy: BrandPolicy) -> list[Violation]:
    allowed, saving = ad_numbers(product), str(product.old_price - product.price)
    found: list[Violation] = []
    for field in ("headline", "body", "cta"):
        text, found_pii = masked(field, ad[field])
        found += found_pii
        found += stop_words(field, text, policy.stop_words)
        found += facts(field, text, allowed)
        found += [Violation(rule="saving", field=field, found=n, allowed=[saving])
                  for n in SAVE.findall(text) if n != saving]
        if "%" in text:
            found.append(Violation(rule="percent_discount", field=field, found="%",
                                   allowed=[f"Save {product.currency} {saving}"]))
    found += length("headline", ad["headline"], policy.max_headline_chars)
    if ad["disclaimer"] != policy.disclaimer:
        found.append(Violation(rule="disclaimer", field="disclaimer", found=mask_pii(ad["disclaimer"]),
                               allowed=[policy.disclaimer]))
    return found


def _num(value: str) -> float:
    return float(value.replace(",", "."))
