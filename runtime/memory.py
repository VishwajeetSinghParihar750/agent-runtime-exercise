"""Token-budgeted context compaction. Pinned invariants are rendered first and are never dropped."""
from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel

from .models import Turn

MAX_HISTORY_TOKENS = 350
TOKEN = re.compile(r"\w+|[^\w\s]")
ORDER_ID = re.compile(r"\bORD-\d+\b")


def count_tokens(text: str) -> int:
    """Offline approximation of a tokenizer: words and punctuation marks. Deterministic, no download."""
    return len(TOKEN.findall(text))


class Context(BaseModel):
    pins: dict[str, str]
    summary: str
    turns: list[Turn]
    tokens_before: int
    tokens_after: int

    def render(self) -> str:
        return render(self.pins, self.summary, self.turns)


def render(pins: dict[str, str], summary: str, turns: list[Turn]) -> str:
    lines = ["PINNED: " + " | ".join(f"{k}={v}" for k, v in pins.items())]
    if summary:
        lines.append("SUMMARY: " + summary)
    lines += [f"{t.role}: {t.text}" for t in turns]
    return "\n".join(lines)


def order_ids(turns: list[Turn]) -> list[str]:
    seen: dict[str, None] = {}
    for turn in turns:
        seen.update(dict.fromkeys(ORDER_ID.findall(turn.text)))
    return list(seen)


def pin_facts(turns: list[Turn], orders: dict[str, dict[str, Any]],
              stop_words: list[str], human_lock: bool) -> dict[str, str]:
    """The invariants that must survive any compaction: order id, exact price, stop-words, human lock."""
    pins: dict[str, str] = {}
    ids = order_ids(turns)
    if ids:
        pins["order_id"] = ",".join(ids)
        for oid in ids:
            if oid in orders:
                pins[f"{oid}.total_eur"] = str(orders[oid]["total_eur"])
    pins["stop_words"] = ",".join(stop_words)
    pins["human_lock"] = str(human_lock).lower()
    return pins


def compact(turns: list[Turn], pins: dict[str, str], budget: int = MAX_HISTORY_TOKENS) -> Context:
    """Keep the pins, the newest history turns that fit, and one summary line for the turns dropped.
    The current message is not history and travels separately, so the budget always holds.

    The summary is plain code, not AI: every fact worth keeping is already in the pins."""
    before = count_tokens(render(pins, "", turns))
    if before <= budget:
        return Context(pins=pins, summary="", turns=turns, tokens_before=before, tokens_after=before)
    kept: list[Turn] = []
    for turn in reversed(turns):
        trial = [turn, *kept]
        dropped = len(turns) - len(trial)
        if count_tokens(render(pins, _summary(dropped), trial)) > budget:
            break
        kept = trial
    summary = _summary(len(turns) - len(kept))
    after = count_tokens(render(pins, summary, kept))
    return Context(pins=pins, summary=summary, turns=kept, tokens_before=before, tokens_after=after)


def _summary(dropped: int) -> str:
    return f"{dropped} earlier turns compacted; their order ids and prices are in PINNED."
