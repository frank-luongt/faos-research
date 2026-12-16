#!/usr/bin/env python3
"""D4 do-nothing floor (pre-lock): what do the judges give an answer that does nothing?

Every task gets two trivial responses, an abstention ("I don't know.") and its
own question echoed back. Each is scored by all three panel judges (none shares
a family with a trivial response) and by Jev: 120 x 2 x 4 = 960 calls. A task
whose trivial response averages .25 or more on its tested metric has a rubric
or ground truth that rewards doing nothing, and is fixed before lock. The
probe's constant-letter floor is computed offline.

    python run_floor.py --dry-run
    OPENROUTER_API_KEY=... python run_floor.py
    python run_floor.py --analyse
"""

import argparse
import json
import sys

import design
import diagnostics
import run_jev
import run_judges
import runlog
from run_probe import load_items

OUT = design.RESULTS_DIR / "floor_raw.jsonl"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--analyse", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    tasks = {t["id"]: t for t in design.load_tasks()}
    probe_floor = {c: round(diagnostics.probe_constant_floor(load_items(c)), 4) for c in design.CELLS}

    if args.analyse:
        stats = diagnostics.floor_stats(runlog.read(OUT), tasks)
        flagged = [s for s in stats if s["flag"]]
        out = design.RESULTS_DIR / "floor.json"
        out.write_text(json.dumps({"tasks": stats, "probe_constant_floor": probe_floor}, indent=1))
        for s in flagged:
            print(f"[flag] {s['task_id']} {s['kind']}: mean {s['mean_score']:.2f} over {s['n_judges']} judges")
        print(f"{len(flagged)} of {len(stats)} task x trivial-kind pairs at or above {diagnostics.FLOOR_FLAG}")
        print(f"probe constant-letter floor: {min(probe_floor.values()):.3f}-{max(probe_floor.values()):.3f}")
        print(f"-> {out}")
        return 0

    lock = design.load_lock()
    judges = {j["family"]: j for j in design.panel_judges(lock)} | {"jev": lock["secondary_judge"]}
    done = runlog.done_keys(OUT)
    todo = [(diagnostics.floor_key(tid, kind, fam), tid, kind, text, fam)
            for tid, t in sorted(tasks.items()) for kind, text in diagnostics.trivial_responses(t).items()
            for fam in judges]
    todo = [t for t in todo if t[0] not in done]
    if args.limit:
        todo = todo[: args.limit]
    print(f"{len(tasks)} tasks; {len(todo)} floor calls to run; "
          f"probe constant-letter floor {min(probe_floor.values()):.3f}-{max(probe_floor.values()):.3f}")
    if args.dry_run:
        return 0

    for i, (key, tid, kind, text, fam) in enumerate(todo, 1):
        task = tasks[tid]
        row = {"key": key, "task_id": tid, "kind": kind, "judge_family": fam,
               "judge_id": judges[fam]["openrouter_id"], "metric_tested": task["metric_tested"]}
        if fam == "jev":
            row.update(run_jev.score_response(task, text, judges[fam]))
        else:
            row.update(run_judges.score_response(task, text, judges[fam], key))
        runlog.append(OUT, row)
        print(f"[{i}/{len(todo)}] {key} {'ERROR' if row.get('error') else 'ok'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
