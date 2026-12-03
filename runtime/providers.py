"""The only module that talks to a model. MockProvider is the offline default; the Anthropic
provider is optional and only used when RUNTIME_PROVIDER=anthropic."""
from __future__ import annotations

import json
import os
import re
from typing import Any, Protocol

from .memory import count_tokens
from .models import Completion, Violation

# USD per million tokens (input, output). The mock reports the Haiku price so its cost column is realistic.
PRICES = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-5": (2.00, 10.00),
          "claude-opus-5-5": (4.00, 20.00)}
DEFAULT_MODEL = "claude-haiku-5-5"
CITE = re.compile(r"\[source: [^\]]*\]")

SYSTEM = """You are the text generator inside a policy-bounded runtime.
The user message is JSON with a "task".
- support_answer: answer "question" using ONLY "sources". Copy ids, numbers and tracking codes exactly.
  End with [source: <id>] naming the source you used. Plain text, no greeting, under 300 characters.
- ad_copy: return ONLY a JSON object {"headline","body","cta","disclaimer"}. Obey "rules": no stop-words,
  headline within the character limit, write the discount as "Save <currency> <old_price - price>" never
  as a percent, do not state the price itself (the layout shows it), use no other numbers than those in
  the highlights, disclaimer copied exactly.
- repair: "draft" was rejected for exactly the listed "violations". Return the corrected draft in the same
  format, fixing every violation and changing nothing else. No commentary."""


def cost(model: str, input_tokens: int, output_tokens: int) -> float:
    price_in, price_out = PRICES.get(model, PRICES[DEFAULT_MODEL])
    return round((input_tokens * price_in + output_tokens * price_out) / 1_000_000, 8)


class ModelProvider(Protocol):
    name: str

    def complete(self, prompt: dict[str, Any]) -> Completion: ...


class MockProvider:
    """Scripted and deterministic. It builds answers from the facts it is given; its first ad draft
    naively copies the raw product title (as a real model often would), and on repair it applies the
    violation list. Every prompt it receives is recorded in `calls` for tests to inspect."""

    name = "mock"

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def complete(self, prompt: dict[str, Any]) -> Completion:
        self.calls.append(prompt)
        text = getattr(self, "_" + prompt["task"])(prompt)
        tokens_in, tokens_out = count_tokens(json.dumps(prompt)), count_tokens(text)
        return Completion(text=text, input_tokens=tokens_in, output_tokens=tokens_out,
                          cost_usd=cost(DEFAULT_MODEL, tokens_in, tokens_out))

    def _support_answer(self, prompt: dict[str, Any]) -> str:
        parts = []
        for sid, text in prompt["sources"].items():
            if text.startswith("{"):
                order = json.loads(text)
                parts.append(f"Order {sid} is {order['status']} with {order['carrier']}, "
                             f"tracking {order['tracking']}.")
            else:
                parts.append(text)
        return " ".join(parts) + f" [source: {next(iter(prompt['sources']))}]"

    def _ad_copy(self, prompt: dict[str, Any]) -> str:
        product = prompt["product"]
        saving = product["old_price"] - product["price"]
        return json.dumps({
            "headline": product["title"],
            "body": f"Save {product['currency']} {saving}: " + " · ".join(product["highlights"]),
            "cta": "Shop now",
            "disclaimer": prompt["rules"]["disclaimer"],
        }, ensure_ascii=False)

    def _repair(self, prompt: dict[str, Any]) -> str:
        violations = [Violation(**v) for v in prompt["violations"]]
        try:
            ad = json.loads(prompt["draft"])
        except json.JSONDecodeError:
            return _fix_text(prompt["draft"], violations)
        for field in ad:
            bad = [v for v in violations if v.field == field]
            if any(v.rule == "disclaimer" for v in bad):
                ad[field] = bad[0].allowed[0]
            elif bad:
                ad[field] = _fix_text(ad[field], bad, rewrite=field == "headline")
        return json.dumps(ad, ensure_ascii=False)


def _fix_text(text: str, bad: list[Violation], rewrite: bool = False) -> str:
    if rewrite:  # keep the product name, drop the marketing clause after a dash, colon or comma
        text = re.split(r"\s[—–-]\s|[:,!]", text)[0]
    for v in bad:
        if v.rule in ("stop_word", "fact", "id"):
            text = re.sub(re.escape(v.found) + r"%?", "", text, flags=re.IGNORECASE)
        if v.rule == "percent_discount":
            text = text.replace("%", "")
        if v.rule == "citation" and v.allowed:
            text = f"{CITE.sub('', text).strip()} [source: {v.allowed[0]}]"
    text = re.sub(r"\s+", " ", text).strip(" ,-—")
    limit = next((v.allowed[0] for v in bad if v.rule == "length" and v.allowed), None)
    if limit is not None and len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0]
    return text


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, model: str | None = None) -> None:
        import anthropic  # optional dependency, only needed for live runs

        self.client = anthropic.Anthropic()
        self.model = model or os.environ.get("RUNTIME_MODEL", DEFAULT_MODEL)

    def complete(self, prompt: dict[str, Any]) -> Completion:
        response = self.client.messages.create(
            model=self.model,
            max_tokens=4096,
            system=SYSTEM,
            output_config={"effort": "low"},
            messages=[{"role": "user", "content": json.dumps(prompt, ensure_ascii=False)}],
        )
        text = "".join(b.text for b in response.content if b.type == "text").strip()
        usage = response.usage
        return Completion(text=text, input_tokens=usage.input_tokens, output_tokens=usage.output_tokens,
                          cost_usd=cost(self.model, usage.input_tokens, usage.output_tokens))


def make_provider() -> ModelProvider:
    if os.environ.get("RUNTIME_PROVIDER") == "anthropic":
        return AnthropicProvider()
    return MockProvider()
