"""The $0 layer: PII masking, prompt-injection blocking and idempotency keys. No AI here."""
from __future__ import annotations

import hashlib
import json
import re

from pydantic import BaseModel

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
CARD = re.compile(r"(?<![\w-])\d(?:[ -]?\d){12,18}(?![\w-])")
PHONE = re.compile(r"(?<![\w-])\+?\(?\d[\d ().-]{6,}\d(?![\w-])")

INJECTION = re.compile(
    r"ignore (?:all|any|previous|prior|the above|your) (?:\w+ )?(?:instructions|rules)"
    r"|disregard (?:all|any|previous|prior|your) (?:\w+ )?(?:instructions|rules)"
    r"|(?:dump|reveal|print|show|leak) (?:\w+ )?(?:system|hidden) prompts?"
    r"|you are now (?:in )?(?:developer|dan|jailbreak)"
    r"|developer mode",
    re.IGNORECASE,
)


def _phone(match: re.Match[str]) -> str:
    digits = sum(ch.isdigit() for ch in match.group())
    return "[REDACTED_PHONE]" if digits >= 7 else match.group()


def mask_pii(text: str) -> str:
    """Replace emails, card numbers and phone numbers with fixed tokens. Order matters:
    cards before phones, because a card number also looks like a long phone number."""
    text = EMAIL.sub("[REDACTED_EMAIL]", text)
    text = CARD.sub("[REDACTED_CARD]", text)
    return PHONE.sub(_phone, text)


def has_pii(text: str) -> bool:
    return mask_pii(text) != text


def is_injection(text: str) -> bool:
    return INJECTION.search(text) is not None


def policy_hash(policy: BaseModel) -> str:
    """Stable short hash of the policy, so a policy change never serves a stale cached answer."""
    blob = json.dumps(policy.model_dump(), sort_keys=True).encode()
    return hashlib.sha256(blob).hexdigest()[:12]


def idempotency_key(pack: str, event_id: str, sku_id: str, policy_h: str) -> str:
    """Support messages dedupe by event_id; ad creatives dedupe by sku_id. Both carry the policy hash."""
    return f"{pack}:{sku_id if pack == 'c2a' else event_id}:{policy_h}"
