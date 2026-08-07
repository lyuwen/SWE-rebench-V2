import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import annotate_test_coverage as atc


def test_parse_verdict_plain_json():
    raw = json.dumps({
        "reasoning": "tests need exact error string",
        "coverage": "not_covered",
        "uncovered_requirements": ["error message 'boom'"],
        "confidence": 0.9,
    })
    v = atc.parse_verdict(raw)
    assert v["coverage"] == "not_covered"
    assert v["uncovered_requirements"] == ["error message 'boom'"]
    assert v["confidence"] == 0.9
    assert v["error"] is None


def test_parse_verdict_fenced_json_with_prose():
    raw = "Here is my answer:\n```json\n{\"coverage\": \"covered\", \"uncovered_requirements\": [], \"reasoning\": \"ok\", \"confidence\": 0.5}\n```\nDone."
    v = atc.parse_verdict(raw)
    assert v["coverage"] == "covered"
    assert v["error"] is None


def test_parse_verdict_invalid_label_becomes_error():
    raw = json.dumps({"coverage": "maybe", "uncovered_requirements": [], "reasoning": "x", "confidence": 0.1})
    v = atc.parse_verdict(raw)
    assert v["coverage"] is None
    assert v["error"] is not None


def test_parse_verdict_unparseable():
    v = atc.parse_verdict("no json here")
    assert v["coverage"] is None
    assert v["uncovered_requirements"] == []
    assert v["error"] is not None


def test_merge_row_does_not_mutate():
    row = {"instance_id": "x", "FAIL_TO_PASS": ["a"]}
    verdict = {"coverage": "covered", "uncovered_requirements": [], "reasoning": "r", "confidence": 1.0, "error": None}
    merged = atc.merge_row(row, verdict)
    assert merged["test_coverage"] == verdict
    assert merged["instance_id"] == "x"
    assert "test_coverage" not in row


def test_read_write_jsonl_roundtrip(tmp_path):
    p = tmp_path / "in.jsonl"
    rows = [{"instance_id": "a", "n": 1}, {"instance_id": "b", "n": 2}]
    atc.write_jsonl(p, rows)
    assert atc.read_jsonl(p) == rows


def test_get_template_vars():
    text = "repo={{ repo }} ps={{ problem_statement }}"
    assert atc.get_template_vars(text) == {"repo", "problem_statement"}


def test_render_template_missing_field_raises():
    text = "{{ repo }} {{ problem_statement }}"
    vars_ = atc.get_template_vars(text)
    try:
        atc.render_template([{"repo": "r"}], text, vars_)
        assert False, "expected KeyError"
    except KeyError as exc:
        assert "problem_statement" in str(exc)


def test_render_template_stringifies_list_field():
    text = "{{ FAIL_TO_PASS }}"
    vars_ = atc.get_template_vars(text)
    out = atc.render_template([{"FAIL_TO_PASS": ["t1", "t2"]}], text, vars_)
    assert "t1" in out[0] and "t2" in out[0]


def test_load_done_keys_missing_file(tmp_path):
    assert atc.load_done_keys(tmp_path / "nope.jsonl", "instance_id") == set()


def test_load_done_keys_reads_existing(tmp_path):
    p = tmp_path / "out.jsonl"
    atc.write_jsonl(p, [{"instance_id": "a"}, {"instance_id": "b"}])
    assert atc.load_done_keys(p, "instance_id") == {"a", "b"}


def test_load_done_keys_skips_rows_without_key(tmp_path):
    p = tmp_path / "out.jsonl"
    atc.write_jsonl(p, [{"instance_id": "a"}, {"other": 1}])
    assert atc.load_done_keys(p, "instance_id") == {"a"}


def test_append_jsonl_creates_and_appends(tmp_path):
    p = tmp_path / "out.jsonl"
    atc.append_jsonl(p, {"instance_id": "a", "n": 1})
    atc.append_jsonl(p, {"instance_id": "b", "n": 2})
    assert atc.read_jsonl(p) == [
        {"instance_id": "a", "n": 1},
        {"instance_id": "b", "n": 2},
    ]


def test_pending_rows_filters_done():
    rows = [{"instance_id": "a"}, {"instance_id": "b"}, {"instance_id": "c"}]
    pending = atc.pending_rows(rows, {"b"}, "instance_id")
    assert [r["instance_id"] for r in pending] == ["a", "c"]


def test_pending_rows_keeps_rows_missing_key():
    rows = [{"instance_id": "a"}, {"other": 1}]
    pending = atc.pending_rows(rows, {"a"}, "instance_id")
    assert pending == [{"other": 1}]


def _tc(coverage, error=None):
    return {"test_coverage": {"coverage": coverage, "error": error}}


def test_is_successful_verdict():
    assert atc.is_successful_verdict({"instance_id": "a", **_tc("covered")})
    assert atc.is_successful_verdict({"instance_id": "a", **_tc("not_covered")})
    assert not atc.is_successful_verdict({"instance_id": "a", **_tc(None, "boom")})
    assert not atc.is_successful_verdict({"instance_id": "a", **_tc("covered", "boom")})
    assert not atc.is_successful_verdict({"instance_id": "a"})


def test_load_done_keys_default_is_presence_based(tmp_path):
    p = tmp_path / "out.jsonl"
    atc.write_jsonl(p, [{"instance_id": "a"}, {"instance_id": "b"}])
    assert atc.load_done_keys(p, "instance_id") == {"a", "b"}


def test_load_done_keys_predicate_excludes_errored(tmp_path):
    p = tmp_path / "out.jsonl"
    atc.write_jsonl(p, [
        {"instance_id": "a", **_tc("covered")},
        {"instance_id": "b", **_tc(None, "JSON decode error")},
    ])
    done = atc.load_done_keys(p, "instance_id", predicate=atc.is_successful_verdict)
    assert done == {"a"}


def test_dedupe_rows_keeps_last_per_key():
    rows = [
        {"instance_id": "a", **_tc(None, "boom")},
        {"instance_id": "b", **_tc("covered")},
        {"instance_id": "a", **_tc("not_covered")},
    ]
    out = atc.dedupe_rows(rows, "instance_id")
    assert [r["instance_id"] for r in out] == ["b", "a"]
    by_id = {r["instance_id"]: r for r in out}
    assert by_id["a"]["test_coverage"]["coverage"] == "not_covered"
    assert by_id["a"]["test_coverage"]["error"] is None


def test_dedupe_rows_keeps_rows_missing_key():
    rows = [{"other": 1}, {"instance_id": "a"}, {"other": 2}]
    out = atc.dedupe_rows(rows, "instance_id")
    assert out == [{"other": 1}, {"instance_id": "a"}, {"other": 2}]
