"""Offline checks of the D1-D4 data-quality diagnostics and the stricter answer and score parsing.

    python tests/test_diagnostics.py   (from RA-3/v6)
"""

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import design  # noqa: E402
import diagnostics as dg  # noqa: E402
from run_judges import parse_scores  # noqa: E402
from run_probe import load_items, parse_letter  # noqa: E402

TASKS = {t["id"]: t for t in design.load_tasks()}


class LetterParsing(unittest.TestCase):
    def test_accepts_stated_answers(self):
        for text, want in [("B", "B"), ("(C)", "C"), ("**D**", "D"), ("A.", "A"), ("Answer: B", "B"),
                           ("The answer is C", "C"), ("ANSWER IS C", "C"), ("C. Because", "C"),
                           ("Option (D)", "D"), ("The answer is **B**.", "B")]:
            self.assertEqual(parse_letter(text), want, text)

    def test_letters_in_prose_are_not_answers(self):
        # the old parser read the upper-cased article "a" as option A
        for text in ["I think a good choice is B", "a", "B or C", "", None,
                     "the answer is a bit unclear", "Answer: B. No, answer: C"]:
            self.assertIsNone(parse_letter(text), text)


class JudgeParsing(unittest.TestCase):
    def test_missing_score_is_an_error_not_zero(self):
        with self.assertRaises(ValueError):
            parse_scores(json.dumps({"rationale": "x"}), "TF")
        with self.assertRaises(ValueError):
            parse_scores(json.dumps({"TF_score": 1, "MA_score": 1, "RC_score": 1}), "ALL")

    def test_out_of_range_score_is_an_error(self):
        with self.assertRaises(ValueError):
            parse_scores(json.dumps({"score": 4}), "MA")

    def test_valid_scores_parse(self):
        self.assertEqual(parse_scores('```json\n{"score": 0.5}\n```', "RC")["RC"], 0.5)
        s = parse_scores(json.dumps({f"{k}_score": 0.25 for k in ("TF", "MA", "RC", "RS")}), "ALL")
        self.assertEqual([s[k] for k in ("TF", "MA", "RC", "RS")], [0.25] * 4)


class Plumbing(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(dg.classify("agent", {"error": "HTTP 500"}), "error")
        self.assertEqual(dg.classify("agent", {"text": "x", "finish_reason": "length"}), "cut_off")
        self.assertEqual(dg.classify("agent", {"text": "  ", "finish_reason": "stop"}), "empty")
        self.assertEqual(dg.classify("probe", {"chosen": None, "finish_reason": "stop"}), "unparsed")
        self.assertEqual(dg.classify("probe", {"chosen": "A"}), "ok")
        self.assertEqual(dg.classify("judge", {"scores": {"TF": 1}}), "ok")

    def test_retried_error_counts_once_in_final_state(self):
        rows = [{"key": "k", "model": "m", "condition": "C1", "error": "timeout"},
                {"key": "k", "model": "m", "condition": "C1", "text": "ok", "finish_reason": "stop"}]
        rep = dg.plumbing_report({"agent": rows})
        self.assertEqual(rep[0]["n"], 1)
        self.assertEqual(rep[0]["non_ok_share"], 0)

    def test_flag_above_two_percent(self):
        rows = [{"key": f"k{i}", "model": "m", "condition": "C3", "text": "t",
                 "finish_reason": "length" if i < 3 else "stop"} for i in range(100)]
        rep = dg.plumbing_report({"agent": rows})[0]
        self.assertTrue(rep["flag"])
        self.assertEqual(len(dg.agent_exclusions(rows)), 3)

    def test_judge_rows_group_by_condition_of_their_response(self):
        logs = {"agent": [{"key": "a1", "model": "m", "condition": "C2b_rag_matched", "text": "t"}],
                "judge": [{"key": "a1|judge=openai", "agent_key": "a1", "judge_family": "openai", "scores": {}}]}
        rep = [r for r in dg.plumbing_report(logs) if r["log"] == "judge"][0]
        self.assertEqual((rep["who"], rep["condition"]), ("openai", "C2b_rag_matched"))


class JudgeRerun(unittest.TestCase):
    def test_sample_is_ten_percent_of_primary_runs_and_stable(self):
        s1 = dg.judge_rerun_sample(list(TASKS))
        s2 = dg.judge_rerun_sample(list(reversed(list(TASKS))))
        self.assertEqual(len(s1), 216)
        self.assertEqual(s1, s2)
        self.assertTrue(all(k.endswith("|1") for k in s1))

    def test_rerun_stats(self):
        primary = [{"key": f"a{i}|judge=openai", "judge_family": "openai", "scores": {"TF": 0.5}} for i in range(10)]
        rerun = [{"key": f"a{i}|judge=openai|rerun", "judge_family": "openai",
                  "scores": {"TF": 0.75 if i < 2 else 0.5}} for i in range(10)]
        s = dg.rerun_stats(primary, rerun)[0]
        self.assertEqual((s["judge"], s["metric"], s["n"]), ("openai", "TF", 10))
        self.assertAlmostEqual(s["share_moved_by_margin"], 0.2)
        self.assertTrue(s["flag"])
        self.assertAlmostEqual(s["mean_abs_diff"], 0.05)

    def test_jev_rerun_pairs_with_its_primary(self):
        primary = [{"key": "a|jev", "scores": {"MA": 0.5}}]
        rerun = [{"key": "a|jev|rerun", "scores": {"MA": 0.5}}]
        s = dg.rerun_stats(primary, rerun)[0]
        self.assertEqual((s["judge"], s["n"], s["flag"]), ("jev", 1, False))


class Scaling(unittest.TestCase):
    def test_sample_is_ten_per_cell(self):
        items = dg.scaling_items({c: load_items(c) for c in design.CELLS})
        self.assertEqual(len(items), 120)
        self.assertEqual(len({i["id"] for i in items}), 120)

    def _rows(self, model, effort, n_right, n=20, reasoning=0):
        return [{"key": f"{model}|i{i}|effort={effort}", "model": model, "effort": effort, "cell": "c",
                 "item_id": f"i{i}", "chosen": "A", "correct": i < n_right, "finish_reason": "stop",
                 "usage": {"completion_tokens_details": {"reasoning_tokens": reasoning}}} for i in range(n)]

    def test_effort_drop_is_flagged(self):
        rows = self._rows("m", "low", 16, reasoning=10) + self._rows("m", "high", 12, reasoning=200)
        s = dg.scaling_stats(rows)[0]
        self.assertTrue(s["flag"])
        self.assertTrue(s["effort_applied"])

    def test_effort_not_applied_is_reported(self):
        rows = self._rows("m", "low", 10) + self._rows("m", "high", 11)
        s = dg.scaling_stats(rows)[0]
        self.assertFalse(s["flag"])
        self.assertFalse(s["effort_applied"])

    def test_item_headroom(self):
        rows = [{"key": f"{m}|{i}", "model": m, "item_id": i, "cell": "c", "chosen": "A",
                 "correct": i == "right"} for m in ("m1", "m2") for i in ("right", "wrong")]
        h = dg.item_headroom(rows)
        self.assertEqual(h["all_wrong"], ["wrong"])
        self.assertEqual(h["all_right_count"], 1)
        self.assertEqual(h["ceiling_cells"], [])


class Floor(unittest.TestCase):
    def test_trivial_responses(self):
        t = next(iter(TASKS.values()))
        tr = dg.trivial_responses(t)
        self.assertEqual(tr["abstain"], dg.TRIVIAL_ABSTAIN)
        self.assertEqual(tr["echo"], t["question"])

    def test_floor_flag_uses_tested_metric(self):
        tid = next(t for t, v in TASKS.items() if v["metric_tested"] == "ALL")
        rows = [{"key": dg.floor_key(tid, "echo", f), "task_id": tid, "kind": "echo",
                 "scores": {"TF": 0.5, "MA": 0.5, "RC": 0.0, "RS": 0.0}} for f in ("a", "b")]
        s = dg.floor_stats(rows, TASKS)[0]
        self.assertAlmostEqual(s["mean_score"], 0.25)
        self.assertTrue(s["flag"])

    def test_probe_constant_floor_near_chance(self):
        for cell in design.CELLS:
            self.assertLess(dg.probe_constant_floor(load_items(cell)), 0.30)


if __name__ == "__main__":
    unittest.main()
