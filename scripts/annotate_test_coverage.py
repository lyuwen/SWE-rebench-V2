#!/usr/bin/env python3
import json
import re

VALID_COVERAGE = {"covered", "partially_covered", "not_covered"}

_JSON_OBJ_RE = re.compile(r"\{.*\}", re.DOTALL)


def _empty_verdict(error: str) -> dict:
    return {
        "coverage": None,
        "uncovered_requirements": [],
        "reasoning": "",
        "confidence": None,
        "error": error,
    }


def parse_verdict(raw: str) -> dict:
    if not raw or not raw.strip():
        return _empty_verdict("empty response")
    match = _JSON_OBJ_RE.search(raw)
    if not match:
        return _empty_verdict("no JSON object found in response")
    try:
        obj = json.loads(match.group(0))
    except json.JSONDecodeError as exc:
        return _empty_verdict(f"JSON decode error: {exc}")
    if not isinstance(obj, dict):
        return _empty_verdict("parsed JSON is not an object")
    coverage = obj.get("coverage")
    if coverage not in VALID_COVERAGE:
        return _empty_verdict(f"invalid coverage label: {coverage!r}")
    reqs = obj.get("uncovered_requirements", [])
    if not isinstance(reqs, list):
        reqs = [str(reqs)]
    confidence = obj.get("confidence")
    if not isinstance(confidence, (int, float)):
        confidence = None
    return {
        "coverage": coverage,
        "uncovered_requirements": reqs,
        "reasoning": str(obj.get("reasoning", "")),
        "confidence": confidence,
        "error": None,
    }


def merge_row(row: dict, verdict: dict) -> dict:
    merged = dict(row)
    merged["test_coverage"] = verdict
    return merged
