"""Trusted runner summaries must not manufacture passing or missing tests."""

from __future__ import annotations

import subprocess
import sys

import pytest

from codesentinel.testing.runner import parse_test_output


@pytest.mark.parametrize(
    ("summary", "passed", "skipped"),
    [
        ("Ran 3 tests in 0.001s\nOK (skipped=2)", 1, 2),
        ("Ran 2 tests in 0.001s\nOK (skipped=2)", 0, 2),
        ("Ran 1 test in 0.001s\nOK (skipped=1)", 0, 1),
    ],
)
def test_unittest_skips_are_not_passing_tests(summary, passed, skipped):
    result = parse_test_output(summary, 0, timed_out=False)
    assert result.passed == passed
    assert result.failed == 0
    assert result.errors == 0
    assert result.skipped == skipped


def test_unittest_real_skip_receipt(tmp_path):
    fixture = tmp_path / "test_counts.py"
    fixture.write_text(
        "import unittest\n"
        "class Counts(unittest.TestCase):\n"
        "    def test_pass(self): self.assertEqual(1 + 1, 2)\n"
        "    @unittest.skip('synthetic skip')\n"
        "    def test_skip(self): self.fail('must not run')\n"
        "if __name__ == '__main__': unittest.main()\n",
        encoding="utf-8",
    )
    completed = subprocess.run(
        [sys.executable, "-I", str(fixture)], capture_output=True, text=True, timeout=10
    )
    assert completed.returncode == 0
    result = parse_test_output(completed.stdout + completed.stderr, 0, timed_out=False)
    assert (result.passed, result.skipped) == (1, 1)


@pytest.mark.parametrize("prefix", ["#", "\N{INFORMATION SOURCE}"])
def test_node_reporters_preserve_skipped_and_todo(prefix):
    summary = (
        f"{prefix} tests 7\n{prefix} pass 3\n{prefix} fail 1\n{prefix} skipped 2\n{prefix} todo 1\n"
    )
    result = parse_test_output(summary, 1, timed_out=False)
    assert result.status == "failed"
    assert (result.passed, result.failed, result.errors, result.skipped) == (3, 1, 0, 3)


def test_nonempty_results_override_incidental_no_tests_text():
    result = parse_test_output("Captured message: no tests ran\n2 passed in 0.01s", 0, False)
    assert result.status == "passed"
    assert result.passed == 2


def test_unittest_failure_uses_last_summary():
    summary = "User log: FAILED (failures=9)\nRan 3 tests in 0.01s\nFAILED (failures=1, skipped=1)"
    result = parse_test_output(summary, 1, False)
    assert (result.passed, result.failed, result.errors, result.skipped) == (1, 1, 0, 1)


@pytest.mark.parametrize("code", [0, 1])
def test_unittest_incomplete_summary_is_an_error(code):
    result = parse_test_output("Ran 3 tests in 0.001s", code, False)
    assert result.status == "error"
    assert result.passed == 0
    assert result.notes


def test_unittest_expected_failure_is_skipped_not_passed():
    result = parse_test_output(
        "Ran 3 tests in 0.001s\nOK (skipped=1, expected failures=1)", 0, False
    )
    assert result.passed == 1
    assert result.skipped == 2


def test_unittest_unexpected_success_is_failure():
    result = parse_test_output("Ran 2 tests in 0.001s\nFAILED (unexpected successes=1)", 1, False)
    assert result.status == "failed"
    assert result.passed == 1
    assert result.failed == 1


def test_pytest_empty_collection_preserves_module_skip():
    result = parse_test_output("collected 0 items / 1 skipped\n1 skipped in 0.04s", 5, False)
    assert result.status == "no_tests"
    assert result.passed == 0
    assert result.skipped == 1


def test_unittest_summary_survives_verbose_postprocessing():
    summary = "Ran 3 tests in 0.001s\nOK (skipped=1)\n" + "coverage row\n" * 50
    result = parse_test_output(summary, 0, False)
    assert result.status == "passed"
    assert result.passed == 2
    assert result.skipped == 1
