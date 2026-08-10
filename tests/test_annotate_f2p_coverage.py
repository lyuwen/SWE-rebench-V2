import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import annotate_f2p_coverage as afc


VALID = ["pkg/test_a.py::test_one", "pkg/test_a.py::test_two", "pkg/test_b.py::test_three"]


def test_parse_verdict_plain_json_filters_to_valid_ids():
    raw = json.dumps({
        "reasoning": "test_one is fully specified",
        "covered_fail_to_pass": ["pkg/test_a.py::test_one"],
        "confidence": 0.8,
    })
    v = afc.parse_verdict(raw, VALID)
    assert v["covered_fail_to_pass"] == ["pkg/test_a.py::test_one"]
    assert v["confidence"] == 0.8
    assert v["error"] is None


def test_parse_verdict_drops_hallucinated_ids():
    raw = json.dumps({
        "covered_fail_to_pass": ["pkg/test_a.py::test_one", "pkg/made_up.py::test_x"],
        "reasoning": "r",
        "confidence": 0.5,
    })
    v = afc.parse_verdict(raw, VALID)
    assert v["covered_fail_to_pass"] == ["pkg/test_a.py::test_one"]
    assert v["error"] is None


def test_parse_verdict_preserves_fail_to_pass_order():
    raw = json.dumps({
        "covered_fail_to_pass": ["pkg/test_b.py::test_three", "pkg/test_a.py::test_one"],
        "reasoning": "r",
        "confidence": 0.5,
    })
    v = afc.parse_verdict(raw, VALID)
    assert v["covered_fail_to_pass"] == ["pkg/test_a.py::test_one", "pkg/test_b.py::test_three"]


def test_parse_verdict_dedupes_ids():
    raw = json.dumps({
        "covered_fail_to_pass": ["pkg/test_a.py::test_one", "pkg/test_a.py::test_one"],
        "reasoning": "r",
        "confidence": 0.5,
    })
    v = afc.parse_verdict(raw, VALID)
    assert v["covered_fail_to_pass"] == ["pkg/test_a.py::test_one"]


def test_parse_verdict_empty_covered_list_is_success():
    raw = json.dumps({"covered_fail_to_pass": [], "reasoning": "none covered", "confidence": 0.9})
    v = afc.parse_verdict(raw, VALID)
    assert v["covered_fail_to_pass"] == []
    assert v["error"] is None


def test_parse_verdict_fenced_json_with_prose():
    raw = 'Sure:\n```json\n{"covered_fail_to_pass": ["pkg/test_a.py::test_two"], "reasoning": "ok", "confidence": 0.5}\n```\nDone.'
    v = afc.parse_verdict(raw, VALID)
    assert v["covered_fail_to_pass"] == ["pkg/test_a.py::test_two"]
    assert v["error"] is None


def test_parse_verdict_missing_field_becomes_error():
    raw = json.dumps({"reasoning": "x", "confidence": 0.1})
    v = afc.parse_verdict(raw, VALID)
    assert v["covered_fail_to_pass"] is None
    assert v["error"] is not None


def test_parse_verdict_non_list_covered_becomes_error():
    raw = json.dumps({"covered_fail_to_pass": "all", "reasoning": "x", "confidence": 0.1})
    v = afc.parse_verdict(raw, VALID)
    assert v["covered_fail_to_pass"] is None
    assert v["error"] is not None


def test_parse_verdict_unparseable():
    v = afc.parse_verdict("no json here", VALID)
    assert v["covered_fail_to_pass"] is None
    assert v["error"] is not None


def test_merge_row_non_destructive():
    row = {"instance_id": "x", "FAIL_TO_PASS": VALID}
    verdict = {"covered_fail_to_pass": ["pkg/test_a.py::test_one"], "reasoning": "r", "confidence": 1.0, "error": None}
    merged = afc.merge_row(row, verdict)
    assert merged["f2p_coverage"] == verdict
    assert merged["FAIL_TO_PASS"] == VALID
    assert "f2p_coverage" not in row


def _partial(coverage):
    return {"test_coverage": {"coverage": coverage, "error": None}}


def test_is_partially_covered():
    assert afc.is_partially_covered({"instance_id": "a", **_partial("partially_covered")})
    assert not afc.is_partially_covered({"instance_id": "a", **_partial("covered")})
    assert not afc.is_partially_covered({"instance_id": "a", **_partial("not_covered")})
    assert not afc.is_partially_covered({"instance_id": "a"})


def _f2p(covered, error=None):
    return {"f2p_coverage": {"covered_fail_to_pass": covered, "error": error}}


def test_is_successful_f2p_verdict():
    assert afc.is_successful_f2p_verdict({"instance_id": "a", **_f2p([])})
    assert afc.is_successful_f2p_verdict({"instance_id": "a", **_f2p(["t"])})
    assert not afc.is_successful_f2p_verdict({"instance_id": "a", **_f2p(None, "boom")})
    assert not afc.is_successful_f2p_verdict({"instance_id": "a", **_f2p(["t"], "boom")})
    assert not afc.is_successful_f2p_verdict({"instance_id": "a"})


def test_request_with_retry_returns_first_success():
    calls = []

    def request_fn():
        calls.append("req")
        return "raw response"

    def parse_fn(raw):
        return {"covered_fail_to_pass": ["t"], "error": None}

    verdict = afc.request_with_retry(request_fn, parse_fn, attempts=3)
    assert verdict["error"] is None
    assert len(calls) == 1  # succeeded first time, no extra attempts


def test_request_with_retry_retries_unparsable_then_succeeds():
    responses = iter(["garbage", "still bad", "good"])

    def request_fn():
        return next(responses)

    def parse_fn(raw):
        if raw == "good":
            return {"covered_fail_to_pass": ["t"], "error": None}
        return {"covered_fail_to_pass": None, "error": "no JSON object found"}

    verdict = afc.request_with_retry(request_fn, parse_fn, attempts=3)
    assert verdict["error"] is None
    assert verdict["covered_fail_to_pass"] == ["t"]


def test_request_with_retry_returns_last_error_when_exhausted():
    attempts_seen = []

    def request_fn():
        attempts_seen.append(1)
        return "garbage"

    def parse_fn(raw):
        return {"covered_fail_to_pass": None, "error": "no JSON object found"}

    verdict = afc.request_with_retry(request_fn, parse_fn, attempts=3)
    assert verdict["error"] == "no JSON object found"
    assert len(attempts_seen) == 3  # all attempts used


def test_request_with_retry_retries_on_raised_exception():
    calls = []

    def request_fn():
        calls.append(1)
        if len(calls) < 2:
            raise RuntimeError("network blip")
        return "good"

    def parse_fn(raw):
        return {"covered_fail_to_pass": [], "error": None}

    verdict = afc.request_with_retry(request_fn, parse_fn, attempts=3)
    assert verdict["error"] is None
    assert len(calls) == 2


def test_request_with_retry_records_final_exception_as_error():
    def request_fn():
        raise RuntimeError("persistent failure")

    def parse_fn(raw):  # never reached
        return {"covered_fail_to_pass": [], "error": None}

    verdict = afc.request_with_retry(request_fn, parse_fn, attempts=2)
    assert verdict["covered_fail_to_pass"] is None
    assert "persistent failure" in verdict["error"]


def _ok(conf, ids=None):
    return {"covered_fail_to_pass": ids or [], "reasoning": "r", "confidence": conf, "error": None}


def test_should_rerun_true_below_threshold():
    assert afc.should_rerun(_ok(0.58), 0.7) is True


def test_should_rerun_false_at_or_above_threshold():
    assert afc.should_rerun(_ok(0.7), 0.7) is False
    assert afc.should_rerun(_ok(0.95), 0.7) is False


def test_should_rerun_false_on_error_verdict():
    assert afc.should_rerun(afc._empty_verdict("boom"), 0.7) is False


def test_should_rerun_false_when_confidence_missing():
    assert afc.should_rerun(_ok(None), 0.7) is False


def test_keep_higher_confidence_picks_larger():
    a, b = _ok(0.58, ["x"]), _ok(0.9, ["y"])
    assert afc.keep_higher_confidence(a, b) is b


def test_keep_higher_confidence_keeps_first_on_tie():
    a, b = _ok(0.7, ["x"]), _ok(0.7, ["y"])
    assert afc.keep_higher_confidence(a, b) is a


def test_keep_higher_confidence_prefers_successful_over_error():
    a, b = _ok(0.4, ["x"]), afc._empty_verdict("boom")
    assert afc.keep_higher_confidence(a, b) is a
    assert afc.keep_higher_confidence(b, a) is a
