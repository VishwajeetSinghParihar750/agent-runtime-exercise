# Architecture

## What exists today

One process, one `Engine`, one in-memory `Store`. Each request passes the $0 gate (duplicate, lock,
PII, injection), then compaction, retrieval, generation, the deterministic censor and at most two
repairs. Only `providers.py` talks to a model; everything else is plain Python, so it is fast, free
and gives the same answer every time.

## (a) Scaling to 10,000 concurrent conversations or SKUs with tight cost

**Make the engine stateless and move state to one shared store.**
`Store` is the only stateful object. Back it with Redis: the idempotency cache becomes
`SET key value NX EX <ttl>` (the `NX` makes the check-and-claim atomic, so two workers that receive
the same event at once still produce one model call), and the lock set becomes a Redis set or a
`locked_until` column in Postgres. Engines then scale horizontally behind a queue.

**Use a queue, partitioned by thread.**
Put requests on a queue (SQS, Kafka or Redis Streams) keyed by `thread_id`. One partition per
thread keeps a conversation's messages in order, so a follow-up cannot overtake the lock written by
the previous message. Workers are async (`AsyncAnthropic`) so one process holds hundreds of
in-flight model calls; 10,000 concurrent conversations is a few dozen worker processes, sized by the
provider's rate limit rather than by CPU.

**Spend money only where it changes the outcome.**
- The $0 layer runs first. Duplicates, locked threads, injections and out-of-KB questions never
  reach a model; in support traffic retries and resends are a large share of events.
- The 350-token compaction caps the history sent per call regardless of conversation length.
- Default to the cheapest model that passes the censor (`claude-haiku-5-5`). Escalate to a larger
  model only for a repair after a cheap draft failed, never by default.
- Keep the system prompt and rules byte-stable and first so prompt caching serves them.
- SKU creatives are not interactive: send them through the Message Batches API at half price, and the
  `sku_id + policy_hash` key means a catalogue re-run only regenerates SKUs whose data or policy
  changed.
- The retry cap bounds worst-case cost per request at three calls. Add a per-tenant daily budget in
  the store that flips new requests to `LOCKED_FOR_HUMAN` when spent.

**Watch it.** Emit one structured log line per `Result` (state, retries, llm_calls, cost_usd, tokens,
latency, violation rules). Alert on the rates that signal drift: repair rate, lock rate, cost per
FINAL, and the most common violation rule. A rising `fact` violation rate means a prompt or model
change is hallucinating before any customer notices.

## (b) Many AI-written PRs a day, without silent bugs

The danger is not code that fails loudly; CI catches that. It is code that passes and is subtly
wrong. The practices that catch it:

1. **Spec first, then an independent review against the spec.** Each PR starts from a short written
   spec (this repo was built from a one-page build plan with the eight interpretation picks). A
   reviewer who did not write the code, a person or a separate agent given only the spec and the
   diff, checks the diff against the spec, not against the author's explanation. Authors grade their
   own work generously; a fresh reader does not. (This repo had one such review; it found swapped
   numbers passing the censor and PII reaching stored violations, both fixed with tests.)
2. **Deterministic guards around every model output.** The censor in this repo is the pattern: the
   model proposes, plain code decides. A bug in a prompt can then only produce a rejected draft, not
   a wrong price in production.
3. **Golden scenario packs and parity on past data.** Every behavior change runs the JSON packs plus a
   replay of recorded real traffic (masked) through old and new code; any diff in state, output or
   cost is shown in the PR and must be explained. "Tests pass" is not enough when the change was
   meant to be a refactor.
4. **Tests that can fail.** Each requirement has a test that asserts the exact value (cost `0.0`,
   `llm_calls == 0`, the exact violation list). Mutation checks in CI (flip a constant, delete a
   guard) prove the tests notice.
5. **CI gates that cannot be skipped.** Lint, types (`mypy --strict`), the full test suite, the demo
   scorecard all-PASS, and a check that no test was deleted or weakened without a reviewer's approval.
6. **New behavior ships behind a switch that defaults off.** Turn it on for one tenant or a small
   percentage, compare its metrics with the baseline, then widen. Rollback is flipping the switch.
7. **Small PRs, one intent each.** A diff a reviewer can hold in their head is a diff a reviewer
   actually reads. Risky areas (money, auth, data deletion, migrations) need a named human approver.
