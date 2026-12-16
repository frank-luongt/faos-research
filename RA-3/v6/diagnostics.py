#!/usr/bin/env python3
"""Data-quality diagnostics D1–D4 (protocol, "Data-quality diagnostics").

These checks say whether the measurements can be trusted. None of them tests a
hypothesis, and none changes the H1–H9 analyses except through the exclusion
and sensitivity rules registered in the protocol.

- D1 judge re-run: a seeded 10% of primary responses is scored a second time by
  the same judges with a different seed (``run_judge_rerun.py``).
- D2 plumbing: every logged call is classed ok, error, cut_off, empty or
  unparsed. Cut-off and empty agent responses are excluded as missing.
- D3 scaling and headroom: a pre-lock pilot checks that higher reasoning effort
  scores at least as well on a probe sample (``run_scaling_pilot.py``); after
  the main probe, items every model misses go to expert review.
- D4 do-nothing floor: trivial responses are scored by the judges before lock
  (``run_floor.py``); the probe's constant-letter floor is computed offline.

    python diagnostics.py              # D2 and D3 headroom reports from results/
"""

import json
import sys
from collections import defaultdict

import design
import runlog

JUDGE_RERUN_SHARE = 0.10
SCORE_MARGIN = 0.05        # the protocol's equivalence and non-inferiority margin
RERUN_FLAG_SHARE = 0.10    # D1: flag a judge if more than this share of scores move by SCORE_MARGIN or more
PLUMBING_FLAG_SHARE = 0.02 # D2: flag a log x model x condition above this non-ok share
SCALING_ITEMS_PER_CELL = 10
SCALING_EFFORTS = ("low", "high")
HEADROOM_CEILING = 0.95    # D3: a cell whose mean probe accuracy reaches this has little headroom
FLOOR_FLAG = 0.25          # D4: a trivial response scoring this much or more flags the task's grading
TRIVIAL_ABSTAIN = "I don't know."

LOGS = {
    "agent": "agent_raw.jsonl",
    "probe": "probe_raw.jsonl",
    "stale": "stale_raw.jsonl",
    "judge": "judge_raw.jsonl",
    "jev": "jev_raw.jsonl",
}


# ---------------------------------------------------------------- D2 plumbing

def classify(kind: str, row: dict) -> str:
    """One logged call's outcome: ok, error, cut_off, empty or unparsed."""
    if row.get("error"):
        return "error"
    if row.get("finish_reason") == "length":
        return "cut_off"
    if kind == "agent" and not (row.get("text") or "").strip():
        return "empty"
    if kind in ("probe", "stale") and row.get("chosen") is None:
        return "unparsed"
    return "ok"


def final_rows(rows: list[dict]) -> list[dict]:
    """The last row per key: an errored call is retried on rerun, so only its final state counts."""
    last = {}
    for r in rows:
        last[r["key"]] = r
    return list(last.values())


def _group(kind: str, row: dict, agent_by_key: dict) -> tuple[str, str]:
    if kind in ("judge", "jev"):
        a = agent_by_key.get(row.get("agent_key"), {})
        return row.get("judge_family") or "jev", a.get("condition", "?")
    return row.get("model", "?"), row.get("condition") or row.get("mode") or "-"


def plumbing_report(logs: dict[str, list[dict]]) -> list[dict]:
    """Outcome counts per log x model (or judge) x condition, flagged above PLUMBING_FLAG_SHARE."""
    agent_by_key = {r["key"]: r for r in logs.get("agent", [])}
    counts = defaultdict(lambda: defaultdict(int))
    for kind, rows in logs.items():
        for r in final_rows(rows):
            counts[(kind, *_group(kind, r, agent_by_key))][classify(kind, r)] += 1
    out = []
    for (kind, who, cond), c in sorted(counts.items()):
        n = sum(c.values())
        bad = n - c.get("ok", 0)
        out.append({"log": kind, "who": who, "condition": cond, "n": n, **dict(c),
                    "non_ok_share": round(bad / n, 4), "flag": bad / n > PLUMBING_FLAG_SHARE})
    return out


def agent_exclusions(agent_rows: list[dict]) -> dict[str, str]:
    """Agent run keys excluded from analysis as missing, with the reason (cut_off or empty)."""
    return {r["key"]: cls for r in final_rows(agent_rows)
            if (cls := classify("agent", r)) in ("cut_off", "empty")}


# ---------------------------------------------------------------- D1 judge re-run

def judge_rerun_sample(task_ids: list[str], lock: dict | None = None) -> list[str]:
    """Seeded 10% of the primary (rep 1) agent runs whose judging is repeated."""
    primary = [design.run_key(r) for r in design.run_matrix(task_ids, lock) if r["rep"] == 1]
    n = round(len(primary) * JUDGE_RERUN_SHARE)
    return sorted(design._rng("judge-rerun").sample(sorted(primary), n))


def rerun_key(primary_key: str) -> str:
    return f"{primary_key}|rerun"


def rerun_stats(primary: list[dict], rerun: list[dict]) -> list[dict]:
    """Per judge and metric: how far the second score moved from the first."""
    first = {r["key"]: r for r in final_rows(primary) if r.get("scores")}
    diffs = defaultdict(list)
    for r in final_rows(rerun):
        if not r.get("scores"):
            continue
        base = first.get(r["key"].removesuffix("|rerun"))
        if not base:
            continue
        who = r.get("judge_family") or "jev"
        for metric, value in r["scores"].items():
            if isinstance(value, (int, float)) and isinstance(base["scores"].get(metric), (int, float)):
                diffs[(who, metric)].append(abs(value - base["scores"][metric]))
    out = []
    for (who, metric), d in sorted(diffs.items()):
        moved = sum(x >= SCORE_MARGIN - 1e-9 for x in d) / len(d)
        out.append({"judge": who, "metric": metric, "n": len(d),
                    "mean_abs_diff": round(sum(d) / len(d), 4), "max_abs_diff": round(max(d), 4),
                    "share_moved_by_margin": round(moved, 4), "flag": moved > RERUN_FLAG_SHARE})
    return out


# ---------------------------------------------------------------- D3 scaling and headroom

def scaling_items(items_by_cell: dict[str, list[dict]]) -> list[dict]:
    """Seeded sample of SCALING_ITEMS_PER_CELL probe items per cell for the effort pilot."""
    out = []
    for cell in sorted(items_by_cell):
        items = sorted(items_by_cell[cell], key=lambda i: i["id"])
        out += design._rng("scaling", cell).sample(items, min(SCALING_ITEMS_PER_CELL, len(items)))
    return out


def scaling_stats(rows: list[dict]) -> list[dict]:
    """Per model: accuracy at each effort, the high-minus-low gap, and whether effort took effect."""
    acc = defaultdict(lambda: [0, 0])
    reasoning = defaultdict(list)
    for r in final_rows(rows):
        if classify("probe", r) in ("error", "cut_off"):
            continue
        a = acc[(r["model"], r["effort"])]
        a[0] += bool(r.get("correct"))
        a[1] += 1
        details = (r.get("usage") or {}).get("completion_tokens_details") or {}
        reasoning[(r["model"], r["effort"])].append(details.get("reasoning_tokens") or 0)
    out = []
    for model in sorted({m for m, _ in acc}):
        lo, hi = acc.get((model, "low"), [0, 0]), acc.get((model, "high"), [0, 0])
        if not lo[1] or not hi[1]:
            continue
        a_lo, a_hi = lo[0] / lo[1], hi[0] / hi[1]
        t_lo = sum(reasoning[(model, "low")]) / len(reasoning[(model, "low")])
        t_hi = sum(reasoning[(model, "high")]) / len(reasoning[(model, "high")])
        out.append({"model": model, "n_low": lo[1], "n_high": hi[1], "acc_low": round(a_lo, 4),
                    "acc_high": round(a_hi, 4), "gap": round(a_hi - a_lo, 4),
                    "reasoning_tokens_low": round(t_lo, 1), "reasoning_tokens_high": round(t_hi, 1),
                    "effort_applied": t_hi > t_lo, "flag": a_hi < a_lo - SCORE_MARGIN})
    return out


def item_headroom(probe_rows: list[dict], group: str = "model") -> dict:
    """Items no model gets right (sent to expert review), items every model gets right,
    and cells whose mean accuracy reaches HEADROOM_CEILING."""
    by_item = defaultdict(dict)
    cells = {}
    for r in final_rows(probe_rows):
        if classify("probe", r) in ("error", "cut_off"):
            continue
        by_item[r["item_id"]][r[group]] = bool(r.get("correct"))
        cells[r["item_id"]] = r["cell"]
    all_wrong = sorted(i for i, v in by_item.items() if v and not any(v.values()))
    all_right = sorted(i for i, v in by_item.items() if v and all(v.values()))
    cell_acc = defaultdict(list)
    for i, v in by_item.items():
        cell_acc[cells[i]] += list(v.values())
    ceiling = sorted(c for c, v in cell_acc.items() if sum(v) / len(v) >= HEADROOM_CEILING)
    return {"all_wrong": all_wrong, "all_right_count": len(all_right), "ceiling_cells": ceiling}


# ---------------------------------------------------------------- D4 do-nothing floor

def trivial_responses(task: dict) -> dict[str, str]:
    """Two do-nothing answers: an abstention and the task's own question echoed back."""
    return {"abstain": TRIVIAL_ABSTAIN, "echo": task["question"]}


def floor_key(task_id: str, kind: str, judge: str) -> str:
    return f"floor|{task_id}|{kind}|judge={judge}"


def floor_stats(rows: list[dict], tasks: dict[str, dict]) -> list[dict]:
    """Per task and trivial kind: the mean score on the task's tested metric(s), flagged at FLOOR_FLAG."""
    got = defaultdict(list)
    for r in final_rows(rows):
        if not r.get("scores"):
            continue
        metric = tasks[r["task_id"]]["metric_tested"]
        names = ("TF", "MA", "RC", "RS") if metric == "ALL" else (metric,)
        vals = [r["scores"][m] for m in names if isinstance(r["scores"].get(m), (int, float))]
        if vals:
            got[(r["task_id"], r["kind"])].append(sum(vals) / len(vals))
    out = []
    for (task_id, kind), v in sorted(got.items()):
        mean = sum(v) / len(v)
        out.append({"task_id": task_id, "kind": kind, "n_judges": len(v), "mean_score": round(mean, 4),
                    "max_score": round(max(v), 4), "flag": mean >= FLOOR_FLAG})
    return out


def probe_constant_floor(items: list[dict]) -> float:
    """Accuracy of always answering the most common key letter: the probe's chance floor."""
    counts = defaultdict(int)
    for it in items:
        counts[it["answer"]] += 1
    return max(counts.values()) / len(items) if items else 0.0


# ---------------------------------------------------------------- report

def load_logs() -> dict[str, list[dict]]:
    return {k: runlog.read(design.RESULTS_DIR / name) for k, name in LOGS.items()}


def main() -> int:
    logs = load_logs()
    if not any(logs.values()):
        print("no run logs in results/ yet; nothing to report")
        return 0
    report = {"plumbing": plumbing_report({k: v for k, v in logs.items() if v}),
              "agent_exclusions": agent_exclusions(logs["agent"]),
              "probe_headroom": item_headroom(logs["probe"]) if logs["probe"] else None}
    out = design.RESULTS_DIR / "diagnostics.json"
    out.write_text(json.dumps(report, indent=1))
    flagged = [r for r in report["plumbing"] if r["flag"]]
    print(f"D2: {len(report['plumbing'])} groups, {len(flagged)} above {PLUMBING_FLAG_SHARE:.0%} non-ok; "
          f"{len(report['agent_exclusions'])} agent runs excluded as missing")
    for r in flagged:
        print(f"  [flag] {r['log']} {r['who']} {r['condition']}: {r['non_ok_share']:.1%} of {r['n']}")
    if report["probe_headroom"]:
        h = report["probe_headroom"]
        print(f"D3: {len(h['all_wrong'])} probe items missed by every model (to expert review); "
              f"{h['all_right_count']} answered by all; ceiling cells: {', '.join(h['ceiling_cells']) or 'none'}")
    print(f"-> {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
