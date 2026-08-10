import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import apply_f2p_coverage as afp


def _row(covered, f2p=None):
    return {
        "instance_id": "x",
        "FAIL_TO_PASS": f2p if f2p is not None else ["a::t1", "a::t2"],
        "f2p_coverage": {"covered_fail_to_pass": covered, "error": None},
    }


def test_keep_row_true_when_covered_nonempty():
    assert afp.keep_row(_row(["a::t1"])) is True


def test_keep_row_false_when_covered_empty():
    assert afp.keep_row(_row([])) is False


def test_keep_row_false_when_no_f2p_coverage():
    assert afp.keep_row({"instance_id": "x", "FAIL_TO_PASS": ["a::t1"]}) is False


def test_keep_row_false_on_error_verdict():
    row = {"instance_id": "x", "FAIL_TO_PASS": ["a::t1"],
           "f2p_coverage": {"covered_fail_to_pass": None, "error": "boom"}}
    assert afp.keep_row(row) is False


def test_apply_moves_original_and_sets_covered():
    row = _row(["a::t2"], f2p=["a::t1", "a::t2"])
    out = afp.apply_coverage(row)
    assert out["ORIGINAL_FAIL_TO_PASS"] == ["a::t1", "a::t2"]
    assert out["FAIL_TO_PASS"] == ["a::t2"]


def test_apply_is_non_destructive_to_input():
    row = _row(["a::t2"], f2p=["a::t1", "a::t2"])
    afp.apply_coverage(row)
    assert row["FAIL_TO_PASS"] == ["a::t1", "a::t2"]
    assert "ORIGINAL_FAIL_TO_PASS" not in row


def test_apply_preserves_other_fields():
    row = _row(["a::t1"])
    row["PASS_TO_PASS"] = ["p::t9"]
    out = afp.apply_coverage(row)
    assert out["PASS_TO_PASS"] == ["p::t9"]
    assert out["f2p_coverage"]["covered_fail_to_pass"] == ["a::t1"]


def test_filter_and_apply_end_to_end():
    rows = [
        _row(["a::t1"], f2p=["a::t1", "a::t2"]),
        _row([], f2p=["a::t1"]),
        {"instance_id": "y", "FAIL_TO_PASS": ["b::t1"]},
    ]
    out = afp.filter_and_apply(rows)
    assert len(out) == 1
    assert out[0]["FAIL_TO_PASS"] == ["a::t1"]
    assert out[0]["ORIGINAL_FAIL_TO_PASS"] == ["a::t1", "a::t2"]
