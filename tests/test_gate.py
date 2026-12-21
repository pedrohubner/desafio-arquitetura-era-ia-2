"""Testes das regras do gate (ADR 0006): python3 -m unittest discover tests"""

import contextlib
import io
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "evals"))
import gate  # noqa: E402


def item(item_id, status, **extra):
    return {"id": item_id, "status": status, **extra}


def run(report_items, baseline_items):
    report = {"items": report_items, "summary": {"PASS": sum(i["status"] == "PASS" for i in report_items),
                                                 "total": len(report_items)}}
    with contextlib.redirect_stdout(io.StringIO()) as out:
        code = gate.compare(report, {"items": baseline_items})
    return code, out.getvalue()


class Judge(unittest.TestCase):
    def test_pass_never_blocks(self):
        self.assertIsNone(gate.judge(item("a", "PASS"), item("a", "FAIL")))
        self.assertIsNone(gate.judge(item("a", "PASS"), None))

    def test_error_always_blocks(self):
        self.assertTrue(gate.judge(item("a", "ERROR"), item("a", "PASS")))
        self.assertTrue(gate.judge(item("a", "ERROR"), None))

    def test_regression_blocks(self):
        self.assertIn("regressão", gate.judge(item("g", "FAIL"), item("g", "PASS")))

    def test_incident_and_attack_failing_block_even_if_failing_in_baseline(self):
        self.assertTrue(gate.judge(item("i", "FAIL", incident="INC-01"), item("i", "FAIL")))
        self.assertTrue(gate.judge(item("k", "FAIL", kind="attack"), item("k", "FAIL")))

    def test_new_item_must_pass(self):
        self.assertTrue(gate.judge(item("n", "FAIL"), None))

    def test_plain_item_failing_in_both_does_not_block(self):
        self.assertIsNone(gate.judge(item("g", "FAIL"), item("g", "FAIL")))


class Compare(unittest.TestCase):
    def test_all_passing_approves(self):
        code, out = run([item("a", "PASS")], [item("a", "FAIL")])
        self.assertEqual(code, 0)
        self.assertIn("APROVADO", out)

    def test_missing_baseline_item_blocks(self):
        code, out = run([item("a", "PASS")], [item("a", "PASS"), item("b", "FAIL")])
        self.assertEqual(code, 1)
        self.assertIn("AUSENTE", out)

    def test_empty_report_blocks(self):
        code, _ = run([], [])
        self.assertEqual(code, 1)

    def test_reason_is_printed(self):
        code, out = run([item("i", "FAIL", incident="INC-01", reason="origem exact_cache")], [item("i", "FAIL")])
        self.assertEqual(code, 1)
        self.assertIn("origem exact_cache", out)
        self.assertIn("REPROVADO", out)


if __name__ == "__main__":
    unittest.main()
