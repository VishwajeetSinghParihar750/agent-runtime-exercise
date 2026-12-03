"""The state machine: gate -> compact -> generate -> validate -> repair (at most twice) -> final or lock.

Every arrow is a plain if-statement. The three $0 exits (duplicate, locked, injection) never reach a model."""
from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from typing import Any

from . import censor
from .gate import idempotency_key, is_injection, mask_pii, policy_hash
from .memory import compact, order_ids, pin_facts
from .models import C2APack, Request, Result, State, SupportPack, Turn, Violation
from .providers import ModelProvider
from .store import Store

MAX_RETRIES = 2
REFUSAL = ("I can't answer that from our knowledge base, so I won't guess. "
           "A human agent will follow up on this conversation.")
ESCALATED = "Our automated answer did not pass quality checks. A human agent will follow up."
BLOCKED = "This message was blocked by policy. Please describe your support question."
LOCKED = "This conversation is with a human agent. No automated reply was sent."

Check = Callable[[str], tuple[Any, list[Violation]]]


class Engine:
    def __init__(self, provider: ModelProvider, support: SupportPack, c2a: C2APack,
                 store: Store | None = None) -> None:
        self.provider = provider
        self.support = support
        self.c2a = c2a
        self.store = store or Store()
        self.policy_hashes = {"support": policy_hash(support.policy), "c2a": policy_hash(c2a.policy)}

    def handle(self, req: Request) -> Result:
        start = time.perf_counter()
        result = self._handle(req)
        result.latency_ms = round((time.perf_counter() - start) * 1000, 3)
        return result

    def _handle(self, req: Request) -> Result:
        key = idempotency_key(req.pack, req.event_id, req.message, self.policy_hashes[req.pack])
        if cached := self.store.get(key):
            return Result(event_id=req.event_id, thread_id=req.thread_id, state=State.DUPLICATE_IGNORED,
                          output=cached.output, source_id=cached.source_id, duplicate_ignored=True)
        if self.store.is_locked(req.thread_id):
            return Result(event_id=req.event_id, thread_id=req.thread_id, state=State.HARD_BLOCKED,
                          output=LOCKED)
        masked = mask_pii(req.message)
        if any(is_injection(text) for text in [masked, *(t.text for t in req.history)]):
            result = Result(event_id=req.event_id, thread_id=req.thread_id,
                            state=State.BLOCKED_INJECTION, output=BLOCKED, masked_message=masked)
        elif req.pack == "support":
            result = self._support(req, masked)
        else:
            result = self._c2a(req)
        self.store.put(key, result)
        return result

    def _support(self, req: Request, masked: str) -> Result:
        history = [Turn(role=t.role, text=mask_pii(t.text)) for t in req.history]
        pins = pin_facts([*history, Turn(role="user", text=masked)], self.support.orders,
                         self.support.policy.stop_words, self.store.is_locked(req.thread_id))
        ctx = compact(history, pins)
        base = dict(event_id=req.event_id, thread_id=req.thread_id, masked_message=masked,
                    tokens_before=ctx.tokens_before, tokens_after=ctx.tokens_after)
        sources = self._retrieve(masked, ctx.pins)
        if not sources:  # out of knowledge base: nothing citable, so refuse without calling a model
            self.store.lock(req.thread_id)
            return Result(state=State.LOCKED_FOR_HUMAN, output=REFUSAL, **base)
        prompt = {"task": "support_answer", "context": ctx.render(), "question": masked, "sources": sources}

        def check(text: str) -> tuple[str, list[Violation]]:
            return text, censor.check_support(text, sources, self.support.policy)

        result = self._generate(req, prompt, check, base)
        if result.state == State.FINAL:
            result.source_id = censor.CITATION.findall(result.output)[0]
        return result

    def _retrieve(self, question: str, pins: dict[str, str]) -> dict[str, str]:
        """source_id -> exact source text. Orders named in the question, or an order pinned earlier in the
        thread when the question is about an order; KB snippets by keyword."""
        words = set(re.findall(r"\w+", question.lower()))
        ids = order_ids([Turn(role="user", text=question)])
        if not ids and words & set(self.support.order_keywords):
            ids = [i for i in pins.get("order_id", "").split(",") if i]
        sources = {oid: json.dumps(self.support.orders[oid]) for oid in ids if oid in self.support.orders}
        for sid, snippet in self.support.kb.items():
            if words & set(snippet.keywords):
                sources[sid] = snippet.text
        return sources

    def _c2a(self, req: Request) -> Result:
        base = dict(event_id=req.event_id, thread_id=req.thread_id, masked_message=req.message)
        product = self.c2a.products.get(req.message)
        if product is None:
            self.store.lock(req.thread_id)
            return Result(state=State.LOCKED_FOR_HUMAN, output=REFUSAL, **base)
        policy = self.c2a.policy
        prompt = {"task": "ad_copy", "product": product.model_dump(),
                  "rules": {"stop_words": policy.stop_words, "max_headline_chars": policy.max_headline_chars,
                            "disclaimer": policy.disclaimer, "discount": "Save <currency> <amount>, never %"}}

        def check(text: str) -> tuple[dict[str, str] | None, list[Violation]]:
            ad, violations = censor.parse_ad(text)
            return ad, violations or censor.check_ad(ad, product, policy)

        result = self._generate(req, prompt, check, base)
        if result.state == State.FINAL:
            result.source_id = req.message
        return result

    def _generate(self, req: Request, prompt: dict[str, Any], check: Check, base: dict[str, Any]) -> Result:
        """Generate, then validate -> repair at most MAX_RETRIES times. The repair prompt carries only the
        rejected draft and its violation list: no history, no KB, no product data."""
        completion = self.provider.complete(prompt)
        calls, spent = 1, completion.cost_usd
        for attempt in range(MAX_RETRIES + 1):
            output, violations = check(completion.text)
            if not violations:
                return Result(state=State.FINAL, output=output, retries=attempt, llm_calls=calls,
                              cost_usd=round(spent, 8), **base)
            if attempt == MAX_RETRIES:
                break
            completion = self.provider.complete({"task": "repair", "draft": completion.text,
                                                 "violations": [v.model_dump() for v in violations]})
            calls, spent = calls + 1, spent + completion.cost_usd
        self.store.lock(req.thread_id)
        return Result(state=State.LOCKED_FOR_HUMAN, output=ESCALATED, retries=MAX_RETRIES, llm_calls=calls,
                      cost_usd=round(spent, 8), violations=violations, **base)
