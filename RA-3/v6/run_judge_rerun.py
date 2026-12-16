#!/usr/bin/env python3
"""D1 judge re-run: score a seeded 10% of primary responses a second time.

Each sampled response is re-scored by the same two panel judges and by Jev, with
byte-identical prompts and a different seed, after ``run_judges.py`` and
``run_jev.py`` have scored it once. The sample is fixed at lock
(``assignments/judge_rerun.json``). About 432 panel and 216 Jev calls.

    python run_judge_rerun.py --dry-run
    OPENROUTER_API_KEY=... python run_judge_rerun.py
    python run_judge_rerun.py --analyse
"""

import argparse
import json
import sys

import design
import diagnostics
import run_jev
import run_judges
import runlog

AGENT_LOG = design.RESULTS_DIR / "agent_raw.jsonl"
OUT = design.RESULTS_DIR / "judge_rerun_raw.jsonl"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--analyse", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    if args.analyse:
        primary = runlog.read(run_judges.OUT) + runlog.read(run_jev.OUT)
        stats = diagnostics.rerun_stats(primary, runlog.read(OUT))
        out = design.RESULTS_DIR / "judge_rerun.json"
        out.write_text(json.dumps(stats, indent=1))
        for s in stats:
            print(f"{'[flag] ' if s['flag'] else ''}{s['judge']:10s} {s['metric']:3s} n={s['n']:4d} "
                  f"mean|d|={s['mean_abs_diff']:.3f} moved>={diagnostics.SCORE_MARGIN}: {s['share_moved_by_margin']:.1%}")
        print(f"-> {out}")
        return 0

    lock = design.load_lock()
    tasks = {t["id"]: t for t in design.load_tasks()}
    sample = set(diagnostics.judge_rerun_sample(list(tasks), lock))
    judges = {j["family"]: j for j in design.panel_judges(lock)}
    jev = lock["secondary_judge"]
    scored = {r["key"]: r for r in diagnostics.final_rows(runlog.read(run_judges.OUT) + runlog.read(run_jev.OUT))
              if r.get("scores")}
    agents = {r["key"]: r for r in diagnostics.final_rows(runlog.read(AGENT_LOG)) if not r.get("error")}
    done = runlog.done_keys(OUT)
    todo = [(k, r) for k, r in scored.items()
            if r["agent_key"] in sample and r["agent_key"] in agents and diagnostics.rerun_key(k) not in done]
    todo.sort(key=lambda kr: kr[0])
    if args.limit:
        todo = todo[: args.limit]
    print(f"{len(sample)} sampled responses, {len(todo)} re-run calls to make")
    if args.dry_run:
        return 0

    for i, (key, first) in enumerate(todo, 1):
        a = agents[first["agent_key"]]
        task = tasks[a["task_id"]]
        rkey = diagnostics.rerun_key(key)
        row = {"key": rkey, "agent_key": a["key"], "judge_family": first.get("judge_family"),
               "judge_id": first["judge_id"], "metric_tested": task["metric_tested"]}
        if first.get("judge_family"):
            row.update(run_judges.score_response(task, a["text"], judges[first["judge_family"]], key, seed_key=rkey))
        else:
            row.update(run_jev.score_response(task, a["text"], jev))
        runlog.append(OUT, row)
        print(f"[{i}/{len(todo)}] {rkey} {'ERROR' if row.get('error') else 'ok'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
