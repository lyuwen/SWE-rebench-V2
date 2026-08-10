#!/usr/bin/env python3
"""Apply F2P coverage annotations to produce a filtered dataset.

Third stage layered on ``annotate_f2p_coverage.py``. Keeps only rows whose
``f2p_coverage.covered_fail_to_pass`` is a non-empty list, preserves the
original F2P set under ``ORIGINAL_FAIL_TO_PASS``, and narrows ``FAIL_TO_PASS``
to the covered subset. All other fields are left untouched.
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from annotate_test_coverage import read_jsonl, write_jsonl  # noqa: E402


def keep_row(row: dict) -> bool:
    """True when the row has a successful, non-empty covered F2P subset."""
    cov = row.get("f2p_coverage")
    if not isinstance(cov, dict) or cov.get("error"):
        return False
    covered = cov.get("covered_fail_to_pass")
    return isinstance(covered, list) and len(covered) > 0


def apply_coverage(row: dict) -> dict:
    """Return a copy with FAIL_TO_PASS narrowed to the covered subset.

    The pre-filter list is preserved under ``ORIGINAL_FAIL_TO_PASS``.
    """
    out = dict(row)
    out["ORIGINAL_FAIL_TO_PASS"] = row.get("FAIL_TO_PASS")
    out["FAIL_TO_PASS"] = list(row["f2p_coverage"]["covered_fail_to_pass"])
    return out


def filter_and_apply(rows: list) -> list:
    return [apply_coverage(r) for r in rows if keep_row(r)]


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Filter to rows with covered FAIL_TO_PASS and narrow the F2P set.",
    )
    parser.add_argument("--input", required=True, help="Annotated JSONL from annotate_f2p_coverage.py.")
    parser.add_argument("--output", required=True, help="Filtered JSONL to write.")
    args = parser.parse_args()

    rows = read_jsonl(args.input)
    kept = filter_and_apply(rows)
    write_jsonl(args.output, kept)
    print(f"kept {len(kept)} of {len(rows)} rows -> {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
