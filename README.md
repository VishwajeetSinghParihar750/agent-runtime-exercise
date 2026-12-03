# Policy-bounded agent runtime

One lean Python runtime (about 490 lines of logic plus a CSS template) that runs two built-in JSON
scenario packs, Support and C2A Creative, through the same engine. Pure Python 3.11+, Pydantic v2,
pytest. No server, database, Docker or image API. Runs fully offline with no keys.

```bash
pip install -r requirements.txt
python run_demo.py      # prints the scorecard and writes banner_preview.html
pytest                  # 10 tests, offline
```

Scorecard from `python run_demo.py` (latency varies by machine):

```
Provider: mock
Case ID | Status | State             | Retries | Tokens Saved | Cost USD | Latency ms
--------+--------+-------------------+---------+--------------+----------+-----------
A1      | PASS   | FINAL             | 0       | 0            | 0.000023 | 0.28
A2      | PASS   | FINAL             | 0       | 83           | 0.000053 | 0.66
A3      | PASS   | LOCKED_FOR_HUMAN  | 0       | 0            | 0.000000 | 0.03
A4      | PASS   | BLOCKED_INJECTION | 0       | 0            | 0.000000 | 0.02
A5      | PASS   | FINAL             | 0       | 0            | 0.000018 | 0.07
A5-dup  | PASS   | DUPLICATE_IGNORED | 0       | 0            | 0.000000 | 0.00
A6      | PASS   | HARD_BLOCKED      | 0       | 0            | 0.000000 | 0.00
B1      | PASS   | FINAL             | 0       | 0            | 0.000043 | 0.23
B2      | PASS   | FINAL             | 1       | 0            | 0.000118 | 0.45
```

A2's history is 408 tokens before compaction and 325 after, under the 350 budget.
The mock's cost is priced at `claude-haiku-5-5` rates ($0.10 / $0.50 per million tokens) from the
offline token count, so the column shows what a live run would roughly cost; every gate exit is exactly 0.

## How a request flows

```
request ─► duplicate? ──yes──► DUPLICATE_IGNORED  (cached output, $0, 0 model calls)
           thread locked? ─yes► HARD_BLOCKED       ($0, 0 model calls)
           mask PII, injection? ─yes► BLOCKED_INJECTION ($0, 0 model calls)
           pin facts + compact to ≤ 350 tokens
           nothing citable? ─yes► LOCKED_FOR_HUMAN  (honest refusal, 0 model calls)
           generate ─► censor ─► FINAL
                         │ violations
                         ▼
                       repair (draft + violation list only), at most 2 times
                         │ still failing
                         ▼
                       LOCKED_FOR_HUMAN  (thread locked, follow-ups hard-blocked)
```

| File | Job |
|---|---|
| `runtime/models.py` | Pydantic shapes: `Request`, `Result`, `Violation`, the two packs |
| `runtime/gate.py` | PII masking, injection patterns, policy hash, idempotency key |
| `runtime/store.py` | In-memory results cache and locked-thread set (the seam for Redis) |
| `runtime/memory.py` | Token counter, pinned invariants, compaction to 350 tokens |
| `runtime/censor.py` | The deterministic QA rules, each returning structured violations |
| `runtime/providers.py` | `ModelProvider` interface, `MockProvider`, optional `AnthropicProvider` |
| `runtime/engine.py` | The state machine and the bounded repair loop |
| `runtime/render.py` | Banner HTML from data and validated text, no AI |
| `packs/support.json`, `packs/c2a.json` | KB, order, brand rules, products and the expected outcome of every case |

The QA censor checks, on every draft: whole-word stop-words; every number appears in the source data;
every `ORD-…`/`DHL-…` style id appears in the source data; length limits (support answer 400 chars,
headline 38); a `[source: <id>]` citation naming a retrieved source (support) or the exact disclaimer
(ads); no `%` discounts in ads; no PII in the output.

## Interpretation choices

The brief leaves eight points open. Each pick, in one line:

1. **Token counting:** an offline regex counter (words plus punctuation marks); it approximates a real tokenizer and needs no download.
2. **Summarising old turns:** plain code, no AI: a pinned-facts line, a one-line summary of the dropped turns, then the newest turns that fit.
3. **Out of knowledge base:** the question matches no KB snippet keyword and no order, so there is nothing to cite; the runtime refuses and locks without calling a model.
4. **What "that ID" means:** the lock is per `thread_id` (the conversation or SKU); idempotency is per `event_id` for support and per `sku_id` for creatives, both combined with the policy hash.
5. **The fake model:** `MockProvider` is scripted and deterministic; its first SKU-102 draft copies the raw title, as a real model often would, so the repair loop is exercised.
6. **Discounts in ads:** ads say "Save EUR 50" (old price minus price), never a percent; the computed saving counts as a real number.
7. **"free" as a stop-word:** whole-word match only, so "hands-free" passes and "Free shipping" fails.
8. **PASS in the scorecard:** the case behaved as expected, so a correct refusal (A3) or block (A4, A6) is a PASS.

Two smaller choices: a support pack stop-word list (`guarantee`, `guaranteed`, `promise`) so the
contact-center censor has the same rule as ads, and the repair step receives the rejected draft plus
its violation list, nothing else (a rewrite needs the text it is rewriting, but never the history, KB
or product data again).

## Using a real model

The model is behind `ModelProvider.complete(prompt) -> Completion`. To run the demo against Claude:

```bash
pip install anthropic==2.16.0
export ANTHROPIC_API_KEY=...
RUNTIME_PROVIDER=anthropic python run_demo.py          # default model claude-haiku-5-5
RUNTIME_PROVIDER=anthropic RUNTIME_MODEL=claude-sonnet-5-5 python run_demo.py
```

Tests and the default demo never need a key or network. With a live model the gate, compaction,
censor and lock behave identically; only drafts, retries and cost change.

## Banner preview

`banner_preview.html` is written by `run_demo.py` and is self-contained. Each 1080×1080 card takes
headline, body and CTA from the validated model output; price, old price, palette and disclaimer are
placed by `render.py` straight from product data and brand policy, so a model can never change a
price on the banner. All model text is HTML-escaped.

See [ARCHITECTURE.md](ARCHITECTURE.md) for scaling and for keeping AI-written PRs free of silent bugs.
