#!/usr/bin/env python3
"""Annotate which FAIL_TO_PASS tests are covered by the problem_statement.

Second-stage annotation layered on top of ``annotate_test_coverage.py``. It
operates only on rows already judged ``partially_covered`` and asks the model,
in a single call per row, which FAIL_TO_PASS test ids the problem_statement
covers. The covered subset is written non-destructively under ``f2p_coverage``;
the original ``FAIL_TO_PASS`` list is left intact so the filter can be applied
downstream when chosen.
"""
import json
import re
import sys
from pathlib import Path

# Reuse the shared JSONL IO / render / resume helpers from the first stage.
sys.path.insert(0, str(Path(__file__).resolve().parent))

from annotate_test_coverage import (  # noqa: E402
    append_jsonl,
    dedupe_rows,
    get_template_vars,
    read_jsonl,
    render_progress,
    render_template,
    request_one,
    write_jsonl,
)

_JSON_OBJ_RE = re.compile(r"\{.*\}", re.DOTALL)


def _empty_verdict(error: str) -> dict:
    return {
        "covered_fail_to_pass": None,
        "reasoning": "",
        "confidence": None,
        "error": error,
    }


def parse_verdict(raw: str, fail_to_pass) -> dict:
    """Parse the model response, keeping only ids present in ``fail_to_pass``.

    The returned ``covered_fail_to_pass`` preserves the order of the original
    FAIL_TO_PASS list, drops hallucinated ids, and deduplicates.
    """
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
    covered = obj.get("covered_fail_to_pass")
    if covered is None:
        return _empty_verdict("missing covered_fail_to_pass field")
    if not isinstance(covered, list):
        return _empty_verdict("covered_fail_to_pass is not a list")

    requested = {str(t) for t in covered}
    ordered = [t for t in fail_to_pass if t in requested]  # keep F2P order, drop hallucinations

    confidence = obj.get("confidence")
    if not isinstance(confidence, (int, float)):
        confidence = None
    return {
        "covered_fail_to_pass": ordered,
        "reasoning": str(obj.get("reasoning", "")),
        "confidence": confidence,
        "error": None,
    }


def request_with_retry(request_fn, parse_fn, attempts: int = 3) -> dict:
    """Call ``request_fn`` and ``parse_fn`` up to ``attempts`` times.

    Retries when the request raises or the parsed verdict carries an ``error``
    (e.g. an empty or unparsable model response). Returns the first successful
    verdict, or the last error verdict once attempts are exhausted.
    """
    verdict = _empty_verdict("no attempts made")
    for _ in range(max(1, attempts)):
        try:
            verdict = parse_fn(request_fn())
        except Exception as exc:  # noqa: BLE001 - record, retry, never abort
            verdict = _empty_verdict(f"request failed: {exc}")
            continue
        if verdict.get("error") is None:
            return verdict
    return verdict


def merge_row(row: dict, verdict: dict) -> dict:
    merged = dict(row)
    merged["f2p_coverage"] = verdict
    return merged


def is_partially_covered(row: dict) -> bool:
    tc = row.get("test_coverage")
    return isinstance(tc, dict) and tc.get("coverage") == "partially_covered"


def is_successful_f2p_verdict(row: dict) -> bool:
    verdict = row.get("f2p_coverage")
    if not isinstance(verdict, dict):
        return False
    return verdict.get("error") is None and verdict.get("covered_fail_to_pass") is not None


def should_rerun(verdict: dict, threshold: float) -> bool:
    """True when a successful verdict reported confidence below ``threshold``.

    Error verdicts are handled by the request-retry path, not here; a verdict
    with no numeric confidence is left as-is (nothing to compare).
    """
    if verdict.get("error") is not None:
        return False
    confidence = verdict.get("confidence")
    if not isinstance(confidence, (int, float)):
        return False
    return confidence < threshold


def keep_higher_confidence(a: dict, b: dict) -> dict:
    """Return whichever verdict is better; ``a`` wins ties.

    A successful verdict always beats an error verdict. Between two successes,
    the higher numeric confidence wins; a missing confidence counts as lowest.
    """
    a_ok = a.get("error") is None
    b_ok = b.get("error") is None
    if a_ok != b_ok:
        return a if a_ok else b

    def _conf(v: dict) -> float:
        c = v.get("confidence")
        return c if isinstance(c, (int, float)) else float("-inf")

    return b if _conf(b) > _conf(a) else a


def load_done_keys(path, key: str, predicate=None) -> set:
    done: set = set()
    if not Path(path).exists():
        return done
    for row in read_jsonl(path):
        if key in row and (predicate is None or predicate(row)):
            done.add(row[key])
    return done


def pending_rows(rows: list, done_keys: set, key: str) -> list:
    return [row for row in rows if row.get(key) not in done_keys]


ROW_KEY = "instance_id"
DEFAULT_INPUT = "SWE-rebench-V2-python-annotated-test-coverage.jsonl"
DEFAULT_OUTPUT = "SWE-rebench-V2-python-annotated-f2p-coverage.jsonl"
DEFAULT_PROMPT_TEMPLATE = "prompts/annotations/f2p_coverage.j2"


def main() -> int:
    import argparse
    from concurrent.futures import ThreadPoolExecutor, as_completed

    parser = argparse.ArgumentParser(
        description="Annotate which FAIL_TO_PASS tests the problem_statement covers "
        "(partially_covered rows only)."
    )
    parser.add_argument("--input", default=DEFAULT_INPUT)
    parser.add_argument("--output", default=DEFAULT_OUTPUT)
    parser.add_argument("--prompt-template", default=DEFAULT_PROMPT_TEMPLATE)
    parser.add_argument("--send", action="store_true")
    parser.add_argument("--model")
    parser.add_argument("--api-base")
    parser.add_argument("--api-key")
    parser.add_argument("--max-workers", type=int, default=50)
    parser.add_argument("--n-limit", type=int, default=None)
    parser.add_argument(
        "--attempts",
        type=int,
        default=3,
        help="Per-row in-process retries on empty/unparsable/failed responses.",
    )
    parser.add_argument(
        "--rerun-below",
        type=float,
        default=None,
        help="If set, re-annotate once when a verdict's confidence is below this "
        "threshold and keep the higher-confidence result (e.g. 0.7).",
    )
    parser.add_argument(
        "--dedupe",
        action="store_true",
        help="Collapse the output file to the last row per instance_id, then exit.",
    )
    args = parser.parse_args()

    if args.dedupe:
        if not Path(args.output).exists():
            sys.stderr.write(f"Nothing to dedupe: {args.output} does not exist\n")
            return 0
        existing = read_jsonl(args.output)
        deduped = dedupe_rows(existing, ROW_KEY)
        write_jsonl(args.output, deduped)
        sys.stderr.write(
            f"Deduped {args.output}: {len(existing)} -> {len(deduped)} row(s)\n"
        )
        return 0

    template_text = Path(args.prompt_template).read_text()
    template_vars = get_template_vars(template_text)

    rows = read_jsonl(args.input)
    partial = [row for row in rows if is_partially_covered(row)]
    sys.stderr.write(
        f"{len(partial)} partially_covered row(s) of {len(rows)} total\n"
    )
    if args.n_limit is not None:
        partial = partial[: args.n_limit]

    if not args.send:
        prompts = render_template(partial, template_text, template_vars)
        write_jsonl(args.output, partial)
        sys.stderr.write(
            f"Rendered {len(prompts)} prompts (no --send); wrote {args.output}\n"
        )
        return 0

    for name in ("model", "api_base", "api_key"):
        if not getattr(args, name):
            raise ValueError(f"--{name.replace('_', '-')} is required when --send is set.")

    done_keys = load_done_keys(args.output, ROW_KEY, predicate=is_successful_f2p_verdict)
    todo = pending_rows(partial, done_keys, ROW_KEY)
    skipped = len(partial) - len(todo)
    if skipped:
        sys.stderr.write(
            f"Resuming: {skipped} row(s) already in {args.output}, {len(todo)} to do\n"
        )

    prompts = render_template(todo, template_text, template_vars)

    from openai import OpenAI

    client = OpenAI(api_key=args.api_key, base_url=args.api_base)

    def annotate_one(idx: int) -> dict:
        fail_to_pass = todo[idx].get("FAIL_TO_PASS") or []

        def one_verdict() -> dict:
            return request_with_retry(
                lambda: request_one(client, args.model, prompts[idx]),
                lambda raw: parse_verdict(raw, fail_to_pass),
                attempts=args.attempts,
            )

        verdict = one_verdict()
        if args.rerun_below is not None and should_rerun(verdict, args.rerun_below):
            verdict = keep_higher_confidence(verdict, one_verdict())
        return verdict

    total = len(prompts)
    completed = 0
    with ThreadPoolExecutor(max_workers=args.max_workers) as executor:
        futures = {
            executor.submit(annotate_one, idx): idx for idx in range(total)
        }
        for future in as_completed(futures):
            idx = futures[future]
            try:
                verdict = future.result()
            except Exception as exc:  # noqa: BLE001 - record, never abort
                verdict = _empty_verdict(f"request failed: {exc}")
            append_jsonl(args.output, merge_row(todo[idx], verdict))
            completed += 1
            sys.stderr.write(render_progress(completed, total))
            sys.stderr.flush()
    if total:
        sys.stderr.write("\n")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
