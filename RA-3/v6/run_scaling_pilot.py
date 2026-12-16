#!/usr/bin/env python3
"""D3 scaling pilot (pre-lock): does higher reasoning effort score at least as well?

A seeded 10 probe items per cell (120 items) are answered closed-book by every
agent model at low and at high reasoning effort: 1,440 calls. A model whose
high-effort accuracy falls more than .05 below its low-effort accuracy, or whose
reasoning tokens do not rise with effort, is flagged; the result informs the
reasoning-effort setting fixed at lock. Items every model x effort misses go to
the experts as possible key errors.

    python run_scaling_pilot.py --dry-run
    OPENROUTER_API_KEY=... python run_scaling_pilot.py
    python run_scaling_pilot.py --analyse
"""

import argparse
import json
import sys

import design
import diagnostics
import runlog
from run_probe import SYSTEM, format_item, load_items, parse_letter

OUT = design.RESULTS_DIR / "scaling_pilot_raw.jsonl"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--analyse", action="store_true")
    ap.add_argument("--models", nargs="*")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    if args.analyse:
        rows = runlog.read(OUT)
        stats = diagnostics.scaling_stats(rows)
        for r in rows:
            r["model_effort"] = f"{r['model']}@{r['effort']}"
        headroom = diagnostics.item_headroom(rows, group="model_effort")
        out = design.RESULTS_DIR / "scaling_pilot.json"
        out.write_text(json.dumps({"by_model": stats, "items_missed_by_all": headroom["all_wrong"]}, indent=1))
        for s in stats:
            print(f"{'[flag] ' if s['flag'] else ''}{s['model']:24s} low={s['acc_low']:.3f} high={s['acc_high']:.3f} "
                  f"gap={s['gap']:+.3f} effort applied={s['effort_applied']}")
        print(f"{len(headroom['all_wrong'])} items missed at every model x effort -> expert review")
        print(f"-> {out}")
        return 0

    lock = design.load_lock()
    models = [m for m in design.agent_models(lock) if not args.models or m["key"] in args.models]
    items = diagnostics.scaling_items({c: load_items(c) for c in design.CELLS})
    done = runlog.done_keys(OUT)
    todo = [(f"{m['key']}|{it['id']}|effort={e}", it, m, e)
            for it in items for m in models for e in diagnostics.SCALING_EFFORTS]
    todo = [t for t in todo if t[0] not in done]
    if args.limit:
        todo = todo[: args.limit]
    print(f"{len(items)} items x {len(models)} models x {len(diagnostics.SCALING_EFFORTS)} efforts; "
          f"{len(todo)} calls to run")
    if args.dry_run:
        return 0

    from openrouter_client import OpenRouterError, chat

    cell_of = {it["id"]: c for c in design.CELLS for it in load_items(c)}
    for i, (key, it, m, effort) in enumerate(todo, 1):
        row = {"key": key, "model": m["key"], "cell": cell_of[it["id"]], "item_id": it["id"],
               "effort": effort, "answer": it["answer"]}
        try:
            res = chat(m["openrouter_id"],
                       [{"role": "system", "content": SYSTEM}, {"role": "user", "content": format_item(it)}],
                       max_tokens=design.PROBE_MAX_TOKENS, temperature=0.0, seed=design.call_seed(key),
                       provider_order=m.get("provider_order") or None, reasoning={"effort": effort})
            row.update({k: res[k] for k in ("served_model", "provider", "usage", "text", "finish_reason")})
            row["chosen"] = parse_letter(res["text"])
            row["correct"] = row["chosen"] == it["answer"]
        except OpenRouterError as exc:
            row["error"] = str(exc)
        runlog.append(OUT, row)
        print(f"[{i}/{len(todo)}] {key} {'ERROR' if row.get('error') else row['correct']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
