# RA-3 v6 run harness

This harness runs the pre-registered RA-3 v6 study: 6 industries × 2 jurisdictions (US, Vietnam) = 12 cells, 3 conditions, and 6 models. The protocol lives in Foundation-AgenticOS at `research-academic/papers/RA-3-Neurosymbolic-Enterprise-AI/RA-3-V6-STUDY-PROTOCOL-DRAFT-2026-10-31.md`.

**Status: pre-lock skeleton.** Nothing has been run. The protocol is locked with a SHA-256 hash only after the PI approves it, and the lock also pins this harness's commit.

## Layout

| File | What it does |
| --- | --- |
| `models.lock.json` | The six agent models, three panel judges and Jev, all pinned to exact OpenRouter IDs with their prices (retrieved 2026-11-12). Its status is `draft-pin` until lock. |
| `design.py` | Cells, conditions, the run matrix (2,160 primary runs plus 216 seeded repeats), the seeded judge-pair rotation and task-set validation. |
| `conditions_v6.py` | C1 and C3 use v5's prompt builders unchanged. C2b is RAG trimmed to the same character budget as the task's C3 context, and any shortfall is logged. |
| `openrouter_client.py` | Stdlib OpenRouter client. Every call records the served model, the routed provider and the usage. |
| `run_probe.py` / `coverage.py` | The 90-item closed-book probe for each cell and model, and coverage computed as probe accuracy. Coverage is never computed from C1 scores. |
| `forecast.py` | Registered forecasts (protocol H7). Writes one predicted lift per cell × model from the probe before any grounded run and prints the file's SHA-256; after the runs it scores calibration and runs the leave-one-industry-out test. |
| `stale.py` / `run_stale.py` | Stale-knowledge arm (protocol H8). Validates the item set in `stale/items.json` (30 per country, at least four industries each, the current value stated in the cell's ontology context), runs each item closed-book and grounded, and runs the H8 test with `--analyse`. Items must be expert-confirmed before they run. |
| `gating.py` | Stage 2, coverage-gated grounding (protocol H9). H9 is tested only in cells with at least five gateable entries (`h9_cells()`; 9 cells on the current tags). Checks the probe-item tags in `probe/tags/<cell>.json`, applies the gating rule (an entry is known if at least two tagged items are all correct; decision patterns and hand-offs never gated), and with `--addendum` registers each gated context's hash before any C3g run. `run_agents.py --stage2` then runs the 792 C3g runs. |
| `run_agents.py` | The agent runs. Output is append-only JSONL, and a rerun resumes where it stopped. |
| `run_judges.py` | Two cross-family judges per response, using v5's rubrics. No judge scores its own family. |
| `run_jev.py` | The secondary judge. Jev answers typed `score` questions on OpenRouter's Decisions API (`/api/alpha/decisions`), one per v5 rubric dimension on a five-level scale keyed by position, never by yes/no names (arXiv 2609.26758 shows typed decision models follow option names over their definitions). A refusal or missing answer is an error, never a 0. `--show <task_id>` prints one request. |
| `freeze_assignments.py` | Writes `assignments/judge_pairs.json`, `assignments/repeats.json` and `assignments/judge_rerun.json` at lock, to be hashed. |
| `diagnostics.py` | Data-quality diagnostics D1–D4 (protocol, "Data-quality diagnostics"). Run alone, it classes every logged call as ok, error, cut-off, empty or unparsed (D2), lists the agent runs excluded as missing, and lists probe items every model misses (D3). Writes `results/diagnostics.json`. |
| `run_judge_rerun.py` | D1. Re-scores a seeded 10% of primary responses (216) with the same two panel judges and Jev, same prompt, different seed: about 650 calls. `--analyse` reports how far scores moved, flagging a judge when more than 10% of its scores move by .05 or more. |
| `run_scaling_pilot.py` | D3, pre-lock. 10 probe items per cell × 6 models at low and high reasoning effort (1,440 calls). `--analyse` flags a model whose high-effort accuracy is more than .05 below low effort, or whose reasoning tokens do not rise. Informs the effort setting fixed at lock. |
| `run_floor.py` | D4, pre-lock. Scores two do-nothing answers per task (an abstention and the question echoed back) with all three panel judges and Jev (960 calls). `--analyse` flags any task whose trivial answer averages .25 or more, and reports the probe's constant-letter floor. |
| `smoke_test.py` | Makes one call to every pinned model to confirm IDs, routing and prices before lock. |
| `tests/test_forecast.py` | Offline checks of the forecast line, the stable hash and the H7 test on synthetic lifts. |
| `tests/test_stale.py` | Offline checks of the stale-set validator and the H8 test on synthetic answers. |
| `tests/test_gating.py` | Offline checks of the gating rule, the gate and the C3g prompt. |
| `tests/test_jev.py` | Offline checks of the Jev request shape and answer parsing. |
| `tests/test_tags.py` | Checks the stage-2 probe tags are complete and resolve in each ontology. |
| `tests/test_diagnostics.py` | Offline checks of D1–D4, the stricter probe answer parser and the judge-score parser that refuses a missing score. |
| `tests/test_design.py` | Offline checks: protocol call counts, no self-judging, balanced rotation, and the C2b budget. |
| `power/` | The four power simulations (1–10 Nov 2026) and their outputs. `power_sim_v4.py` is the adopted US+VN design. |

Run logs go to `results/`, which is gitignored. They are released with the paper under the Data Availability policy.

## Commands (from `RA-3/v6`)

```bash
python tests/test_design.py                       # offline, no key
python run_agents.py --dry-run --v5-tasks         # prompt sizes on v5's tasks
OPENROUTER_API_KEY=... python smoke_test.py       # ~7 tiny calls
OPENROUTER_API_KEY=... python run_scaling_pilot.py  # D3, pre-lock: 1,440 calls
OPENROUTER_API_KEY=... python run_floor.py          # D4, pre-lock: 960 calls
python run_scaling_pilot.py --analyse; python run_floor.py --analyse
OPENROUTER_API_KEY=... python run_probe.py        # 6,480 calls
OPENROUTER_API_KEY=... python run_agents.py       # ~2,376 calls
OPENROUTER_API_KEY=... python run_judges.py       # ~4,752 calls
OPENROUTER_API_KEY=... python run_jev.py          # ~2,376 Jev calls
OPENROUTER_API_KEY=... python run_judge_rerun.py  # D1: ~650 calls, after judging
python run_judge_rerun.py --analyse
python diagnostics.py                             # D2 plumbing and D3 probe headroom
python coverage.py
python forecast.py                                # after the probe, before any grounded run
OPENROUTER_API_KEY=... python run_stale.py       # 720 calls, once the items are confirmed
python gating.py --addendum                       # stage 2: after the probe, before any C3g run
OPENROUTER_API_KEY=... python run_agents.py --stage2   # 792 C3g runs
```

## Study materials (draft, awaiting expert review)

All 12 cells now have their materials:

- `../ontology_context/<cell>.json`: one ontology per cell (v5's five files keep their v5 names: `fintech`, `insurance`, `healthcare`, `banking_vn`, `insurance_vn`).
- `tasks_v6.json`: 120 tasks, 10 per cell in v5's mix. v5's 50 tasks are reused unchanged for their five cells; the 70 new tasks live in `pilot/tasks_<cell>.json`. Rebuild with `python build_tasks.py`.
- `probe/<cell>.json`: 90 multiple-choice items per cell (1,080 in all), each with a seeded, balanced answer key. No probe item repeats a task question, though some test facts the tasks also use.
- **RAG corpora.** C2b fills each task's C3 budget from the cell's retrieval text. The largest shortfall over all 120 tasks is 195 characters. v5's five cells keep their v5 `rag_chunks` byte for byte, so v5's C2 prompts still rebuild. Their extra v6 text is in `rag_chunks_v6`, which restates the cell's own ontology as prose and adds no new facts.

Where current law superseded v5 content, v6 applies `corrections.json` on load, leaving v5's files untouched. `V5-TO-V6-DIFF.md` lists every edit.

`EXPERT-CHECK.md` lists the facts most likely to need correction, as well as v5 ground truth that looks out of date. Those facts should be verified by the domain experts before lock.

## Still to build before lock

- **Stale-knowledge set.** 60 draft items in `stale/items.json` (30 per country) and 28 draft US rule additions in `corrections.json`; experts confirm both (see `EXPERT-CHECK.md`), then mark items `confirmed`. The [H8 coordinator runbook](reconciliation/README.md) explains how to reconcile returned worksheets before adjudication.
- **Probe tags for stage 2.** Done 2026-11-22: all 1,080 items are tagged in `probe/tags/<cell>.json` (rule in `probe/tags/README.md`); `python gating.py` reports `tags complete`. A second coder should spot-check them before lock.
- **v5 corrections.** Experts confirm the draft corrections in `corrections.json` (listed in `V5-TO-V6-DIFF.md`); rerun `python corrections.py` and `python build_tasks.py` after any edit.
- **Jev adapter.** Written 2026-11-22 (`run_jev.py`) against OpenRouter's Decisions API docs. The smoke test now calls Jev on that endpoint, which confirms the format before lock.
- **Pre-lock diagnostics (added 2026-12-16).** Run `run_scaling_pilot.py` and `run_floor.py` after the smoke test. Fix any task the floor flags, send items missed at every model × effort to the experts, and use the pilot to set reasoning effort.
- **Parsing fixes (2026-12-16).** The probe parser no longer reads a letter appearing in prose as an answer (an upper-cased "a" used to count as option A); unparsed replies count as incorrect and are reported. A judge reply without its score field is now an error that is retried, not a silent 0. Judge and probe rows now log `finish_reason`.
- **Settings to decide at lock** (see `settle_at_lock` in `models.lock.json`): reasoning effort, the provider order for each model, and the provider fallback policy.
