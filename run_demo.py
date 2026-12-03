"""Run both packs through one engine, print the scorecard and write banner_preview.html.

Offline by default (MockProvider). Set RUNTIME_PROVIDER=anthropic and ANTHROPIC_API_KEY for a live model."""
from __future__ import annotations

import json
from pathlib import Path

from runtime.engine import Engine
from runtime.models import C2APack, Case, Result, State, SupportPack
from runtime.providers import make_provider
from runtime.render import render_card, render_page

ROOT = Path(__file__).parent
GATE_STATES = {State.DUPLICATE_IGNORED, State.HARD_BLOCKED, State.BLOCKED_INJECTION}


def load_packs() -> tuple[SupportPack, C2APack]:
    support = SupportPack.model_validate_json((ROOT / "packs/support.json").read_text())
    c2a = C2APack.model_validate_json((ROOT / "packs/c2a.json").read_text())
    return support, c2a


def passed(case: Case, result: Result) -> bool:
    """PASS means the case behaved as expected, so a correct refusal or block is a PASS."""
    exp = case.expect
    seen = json.dumps(result.output, ensure_ascii=False) + result.masked_message
    return (result.state == exp.state
            and all(s in seen for s in exp.contains)
            and not any(s in seen for s in exp.absent)
            and (exp.source_id is None or result.source_id == exp.source_id)
            and (exp.retries is None or result.retries == exp.retries)
            and result.duplicate_ignored == exp.duplicate_ignored
            and (result.state not in GATE_STATES or (result.cost_usd == 0.0 and result.llm_calls == 0)))


def main() -> int:
    support, c2a = load_packs()
    engine = Engine(make_provider(), support, c2a)
    rows, cards, failures = [], [], 0
    for case in [*support.cases, *c2a.cases]:
        result = engine.handle(case.request)
        ok = passed(case, result)
        failures += not ok
        rows.append((case.id, "PASS" if ok else "FAIL", result.state.value, str(result.retries),
                     str(result.tokens_before - result.tokens_after), f"{result.cost_usd:.6f}",
                     f"{result.latency_ms:.2f}"))
        if case.request.pack == "c2a" and result.state == State.FINAL:
            sku = case.request.message
            cards.append(render_card(sku, c2a.products[sku], result.output, c2a.policy, result.retries))

    header = ("Case ID", "Status", "State", "Retries", "Tokens Saved", "Cost USD", "Latency ms")
    widths = [max(len(r[i]) for r in [header, *rows]) for i in range(len(header))]
    line = "-+-".join("-" * w for w in widths)
    print(f"Provider: {engine.provider.name}")
    for i, row in enumerate([header, *rows]):
        print(" | ".join(cell.ljust(w) for cell, w in zip(row, widths)).rstrip())
        if i == 0:
            print(line)
    print(f"\n{len(rows) - failures}/{len(rows)} cases passed")

    (ROOT / "banner_preview.html").write_text(render_page(cards, c2a.policy))
    print("Wrote banner_preview.html")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
