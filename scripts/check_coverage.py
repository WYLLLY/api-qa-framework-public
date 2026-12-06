"""Enforce the percentage of actual covered branches in coverage.py JSON."""

import json
import sys
from pathlib import Path


def main() -> int:
    path = Path(sys.argv[1])
    totals = json.loads(path.read_text(encoding="utf-8"))["totals"]
    covered, total = totals["covered_branches"], totals["num_branches"]
    if total < 1:
        print("Coverage contains no branches", file=sys.stderr)
        return 1
    print(f"Core branch coverage: {covered}/{total} ({100 * covered / total:.2f}%)")
    return int(100 * covered < 90 * total)


if __name__ == "__main__":
    raise SystemExit(main())
