"""Contracts for backend and browser shard coverage and duration merging (no database)."""

from collections import Counter
import json
from pathlib import Path
import re
import tempfile
import unittest

from backend_test_shards import BROWSER_SELECTION, merge_durations, verify_partition

ROOT = Path(__file__).resolve().parents[1]


def workflow_job(name):
    workflow = (ROOT / ".github/workflows/tests-on-pr.yaml").read_text()
    return re.search(rf"(?ms)^  {name}:\n.*?(?=^  \S|\Z)", workflow)[0]


class BackendShardTests(unittest.TestCase):
    def test_partition_requires_equal_multisets_and_no_overlap(self):
        full = Counter(["a", "b", "c"])
        verify_partition(full, [Counter(["a", "c"]), Counter(["b"])])
        for shards in (
            [Counter(["a"]), Counter(["b"])],
            [Counter(["a", "b"]), Counter(["b", "c"])],
            [Counter(["a", "b"]), Counter(["c", "extra"])],
        ):
            with self.subTest(shards=shards), self.assertRaises(ValueError):
                verify_partition(full, shards)

    def test_duplicate_full_collection_cannot_hide_overlap(self):
        with self.assertRaises(ValueError):
            verify_partition(Counter(["a", "a"]), [Counter(["a"]), Counter(["a"])])

    def test_merge_preserves_measured_durations_and_rejects_duplicate_nodes(self):
        with tempfile.TemporaryDirectory() as directory:
            first, second = [Path(directory) / name for name in ("one.json", "two.json")]
            first.write_text(json.dumps({"a": 1.25}))
            second.write_text(json.dumps({"b": 2.5}))
            self.assertEqual(merge_durations([first, second], expected=2), {"a": 1.25, "b": 2.5})
            second.write_text(json.dumps({"a": 3}))
            with self.assertRaises(ValueError):
                merge_durations([first, second], expected=2)

    def test_merge_rejects_a_missing_or_surplus_shard_file(self):
        with tempfile.TemporaryDirectory() as directory:
            first, second = [Path(directory) / name for name in ("one.json", "two.json")]
            first.write_text(json.dumps({"a": 1.25}))
            second.write_text(json.dumps({"b": 2.5}))
            with self.assertRaises(ValueError):
                merge_durations([first], expected=2)
            with self.assertRaises(ValueError):
                merge_durations([first, second], expected=1)


class BrowserShardWiringTests(unittest.TestCase):
    """`check N --browser` proves that N groups hold every scenario once; CI has to run exactly those groups."""

    def test_ci_runs_every_group_of_the_checked_browser_split(self):
        shards = workflow_job("browser-shards")
        count = int(re.search(r"backend_test_shards\.py check (\d+) --browser", workflow_job("backend-checks"))[1])
        self.assertEqual(re.search(r"shard: \[(.*)\]", shards)[1], ", ".join(map(str, range(1, count + 1))))
        self.assertIn(f"--splits {count} --group ${{{{ matrix.shard }}}} --splitting-algorithm least_duration", shards)
        result = workflow_job("browser")
        self.assertIn("needs: [plan, browser-shards]", result)
        self.assertIn(f"--expected {count} backend/.test_durations_browser ", result)

    def test_the_check_splits_what_the_shards_run(self):
        self.assertEqual(BROWSER_SELECTION,
                         ("tests/bdd", "-m", "browser", "--durations-path", ".test_durations_browser"))
        self.assertIn("pytest tests/bdd --run-browser -m browser $(PYTEST_ARGS)", (ROOT / "Makefile").read_text())
        shards = workflow_job("browser-shards")
        self.assertIn("cp backend/.test_durations_browser ", shards)
        self.assertIn("make test-browser PYTEST_ARGS=", shards)


if __name__ == "__main__":
    unittest.main()
