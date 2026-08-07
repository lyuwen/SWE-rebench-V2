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
