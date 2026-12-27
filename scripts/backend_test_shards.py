"""Check real pytest shard collections and merge CI duration measurements (backend and browser shards)."""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys

# The browser scenarios are split like the backend suite, with timings of their own: `.test_durations` holds them
# only as skipped tests. The selection is the one `make test-browser` runs.
BROWSER_FULL = ("-m", "browser")
BROWSER_SELECTION = ("tests/bdd", "-m", "browser", "--durations-path", ".test_durations_browser")


def verify_partition(full, shards):
    combined = sum(shards, Counter())
    duplicates = [node for node, count in combined.items() if count > 1]
    missing, extra = full - combined, combined - full
    if not full or missing or extra or duplicates:
        raise ValueError(
            f"Invalid shard partition: missing={list(missing.items())[:10]}, "
            f"extra={list(extra.items())[:10]}, overlap={duplicates[:10]}"
        )


def collect(*selection):
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:randomly", *selection],
        text=True, capture_output=True, check=True,
    )
    return Counter(line for line in result.stdout.splitlines() if line.startswith("tests/") and "::" in line)


def check_shards(shards, full_selection=(), shard_selection=()):
    full = collect(*full_selection)
    # Each collection is a process of its own; side by side they keep the CI job inside its time limit.
    with ThreadPoolExecutor(max_workers=os.cpu_count()) as pool:
        groups = list(pool.map(lambda group: collect(*shard_selection, "--splits", str(shards), "--group", str(group),
                                                     "--splitting-algorithm", "least_duration"),
                               range(1, shards + 1)))
    verify_partition(full, groups)
    print(f"Shard coverage: {sum(full.values())} tests exactly once; "
          f"group sizes: {[sum(group.values()) for group in groups]}")


def merge_durations(paths, expected):
    # A missing shard artifact must not yield a silently partial refresh candidate.
    if len(paths) != expected:
        raise ValueError(f"Expected {expected} shard measurement files, got {len(paths)}: {[p.name for p in paths]}")
    merged = {}
    for path in paths:
        durations = json.loads(path.read_text())
        if not durations:
            raise ValueError(f"Empty duration measurements: {path}")
        overlap = merged.keys() & durations.keys()
        if overlap:
            raise ValueError(f"Duplicate duration measurements: {sorted(overlap)[:10]}")
        merged.update(durations)
    return dict(sorted(merged.items()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    check = commands.add_parser("check", help="Collect the full suite and every shard without running fixtures")
    check.add_argument("shards", type=int)
    check.add_argument("--browser", action="store_true",
                       help="every @browser scenario of the whole test tree against the browser shards")
    merge = commands.add_parser("merge", help="Merge disjoint CI shard measurements for a reviewed refresh commit")
    merge.add_argument("output", type=Path)
    merge.add_argument("--expected", type=int, required=True, help="number of shard files that must be present")
    merge.add_argument("inputs", type=Path, nargs="+")
    args = parser.parse_args()
    try:
        if args.command == "check":
            if args.shards < 1:
                parser.error("shards must be positive")
            check_shards(args.shards, *((BROWSER_FULL, BROWSER_SELECTION) if args.browser else ()))
        else:
            args.output.write_text(json.dumps(merge_durations(args.inputs, args.expected), indent=2) + "\n")
    except subprocess.CalledProcessError as error:
        print(error.stdout, file=sys.stderr)
        print(error.stderr, file=sys.stderr)
        raise SystemExit(error.returncode) from None
    except ValueError as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
