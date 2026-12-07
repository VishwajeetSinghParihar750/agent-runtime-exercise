# Architecture

## How it works today

Everything runs in one process: one `Engine` and one in-memory `Store`.

A request goes through these steps in order:

1. **The $0 checks.** Is it a duplicate? Is the thread locked for a human? Mask personal data. Is it
   a prompt injection? None of these call a model.
2. **Compaction.** Shrink the chat history to 350 tokens, keeping the pinned facts.
3. **Retrieval.** Find the facts the answer is allowed to quote.
4. **Generation.** The model writes a draft.
5. **The censor.** Plain code checks the draft. If it fails, the model gets up to two repairs.

Only `providers.py` talks to a model. Everything else is plain Python, so it's fast, free and gives the
same answer every time.

## (a) Scaling to 10,000 conversations or SKUs at once, cheaply

### 1. Keep the engine stateless and put state in one shared store

`Store` is the only part that holds state, so it's the only part that has to change.

- **The duplicate cache moves to Redis:** `SET key value NX EX <ttl>`. `NX` means "only if it doesn't
  exist yet", so the check and the claim happen in one step. If two workers get the same event at the
  same moment, only one of them calls the model.
- **The locked-thread list** becomes a Redis set, or a `locked_until` column in Postgres.

After that, you can run as many engines as you like behind a queue.

### 2. Put requests on a queue, split by thread

Use SQS, Kafka or Redis Streams, keyed by `thread_id`.

- All messages from one conversation go to the same partition, so they stay in order. A follow-up
  can't overtake the lock written by the message before it.
- Workers are async (`AsyncAnthropic`), so one process can wait on hundreds of model calls at once.
- 10,000 conversations at once is a few dozen worker processes. The limit is the model provider's
  rate limit, not CPU.

### 3. Only spend money where it changes the result

- **The $0 checks run first.** Duplicates, locked threads, injections and questions we can't answer
  never reach a model. In support traffic, retries and resends are a big share of all events.
- **Compaction caps every call at 350 tokens of history**, however long the conversation gets.
- **Start with the cheapest model that passes the censor** (`claude-haiku-5-5`). Only use a bigger
  model for a repair, after a cheap draft has already failed.
- **Keep the system prompt and rules identical and at the start of every call**, so prompt caching
  can serve them.
- **Ad copy isn't live chat**, so send it through the Message Batches API at half price. Because the
  cache key is `sku_id + policy_hash`, re-running a whole catalogue only regenerates the SKUs whose
  data or rules changed.
- **The worst case is capped:** at most three model calls per request. On top of that, give each
  customer a daily budget in the store. Once it's spent, new requests go to a human
  (`LOCKED_FOR_HUMAN`).

### 4. Watch it

Log one structured line per result: state, retries, model calls, cost, tokens, latency and which
censor rules failed.

Alert when these rates move:

- how often drafts need a repair
- how often threads get locked for a human
- cost per finished answer
- the most common censor rule that fails

A rising rate of `fact` failures means a prompt or model change has started inventing facts, and you
see it before a customer does.

## (b) Many AI-written PRs a day without silent bugs

Code that breaks loudly isn't the problem: CI catches it. The problem is code that passes everything
and is still quietly wrong. This is what catches it:

1. **Write a short spec first, then have someone else review the diff against it.** This repo was
   built from a one-page plan with eight written interpretation calls. The reviewer should be someone
   who didn't write the code: a person, or a separate agent that gets only the spec and the diff. They
   check the diff against the spec, not against the author's explanation. Authors go easy on their own
   work; a fresh reader doesn't. This repo had one such review. It found two real bugs, the censor
   accepting swapped numbers and personal data being stored in violations, and both were fixed with
   tests.

2. **Put plain-code checks around everything a model writes.** The censor here is the pattern: the
   model suggests, code decides. A bad prompt can then only produce a rejected draft, never a wrong
   price in production.

3. **Replay real traffic through the old and new code.** Every change that touches behavior runs the
   JSON test packs plus a replay of recorded, masked real traffic through both versions. Any difference
   in state, output or cost shows up in the PR and has to be explained. "Tests pass" isn't enough when
   the change was supposed to be a refactor.

4. **Write tests that can actually fail.** Each requirement gets a test that checks the exact value:
   cost `0.0`, `llm_calls == 0`, the exact list of violations. Mutation checks in CI (change a
   constant, delete a check) prove the tests notice.

5. **Make CI impossible to skip.** Lint, strict types (`mypy --strict`), the full test suite, an
   all-PASS demo scorecard, and a check that no test was deleted or weakened without a reviewer
   signing off.

6. **Ship in watch mode first, then launch fully.** New behavior goes out behind a switch with three
   settings:
   - **off:** the old behavior runs, as today.
   - **watch:** the new code runs next to the old one on real traffic and logs what it would have
     done, but the old behavior still decides. We compare the two on real data with no risk to
     customers.
   - **on:** once watch mode shows no surprises, turn it on for one customer or a small percentage,
     compare its numbers with the old behavior, then widen it to everyone.

   Rolling back at any stage is flipping the switch.

7. **Keep PRs small, one purpose each.** A reviewer actually reads a diff they can hold in their head.
   Risky areas (money, logins, deleting data, migrations) need a named human to approve.
