#!/usr/bin/env python3
import json
import re
import sys
from pathlib import Path

from jinja2 import Environment, StrictUndefined, meta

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


def read_jsonl(path) -> list:
    rows = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def write_jsonl(path, rows) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, ensure_ascii=False))
            fh.write("\n")


def get_template_vars(template_text: str) -> set:
    return set(meta.find_undeclared_variables(Environment().parse(template_text)))


def render_template(records: list, template_text: str, template_vars: set) -> list:
    env = Environment(undefined=StrictUndefined)
    template = env.from_string(template_text)
    rendered = []
    for idx, record in enumerate(records):
        missing = sorted(var for var in template_vars if var not in record)
        if missing:
            raise KeyError(
                f"Record {idx} is missing template fields: {', '.join(missing)}."
            )
        rendered.append(template.render(**record))
    return rendered


def render_progress(done: int, total: int, bar_width: int = 30) -> str:
    if total <= 0:
        return "\rProgress: 0/0"
    filled = int(bar_width * done / total)
    bar = "#" * filled + "-" * (bar_width - filled)
    return f"\rProgress: {done}/{total} [{bar}]"


DEFAULT_INPUT = "SWE-rebench-V2-python-annotated.jsonl"
DEFAULT_OUTPUT = "SWE-rebench-V2-python-annotated-test-coverage.jsonl"
DEFAULT_PROMPT_TEMPLATE = "prompts/annotations/test_coverage.j2"


def request_one(client, model: str, prompt: str) -> str:
    completion = client.chat.completions.create(
        model=model,
        messages=[
            {"role": "system", "content": ""},
            {"role": "user", "content": prompt},
        ],
    )
    if completion.choices and completion.choices[0].message:
        return completion.choices[0].message.content or ""
    return ""


def main() -> int:
    import argparse
    from concurrent.futures import ThreadPoolExecutor, as_completed

    parser = argparse.ArgumentParser(
        description="Annotate whether problem_statement covers FAIL_TO_PASS tests."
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
    args = parser.parse_args()

    template_text = Path(args.prompt_template).read_text()
    template_vars = get_template_vars(template_text)

    rows = read_jsonl(args.input)
    if args.n_limit is not None:
        rows = rows[: args.n_limit]

    prompts = render_template(rows, template_text, template_vars)

    if not args.send:
        write_jsonl(args.output, rows)
        sys.stderr.write(f"Rendered {len(rows)} prompts (no --send); wrote {args.output}\n")
        return 0

    for name in ("model", "api_base", "api_key"):
        if not getattr(args, name):
            raise ValueError(f"--{name.replace('_', '-')} is required when --send is set.")

    from openai import OpenAI

    client = OpenAI(api_key=args.api_key, base_url=args.api_base)

    verdicts: dict = {}
    total = len(prompts)
    completed = 0
    with ThreadPoolExecutor(max_workers=args.max_workers) as executor:
        futures = {
            executor.submit(request_one, client, args.model, prompt): idx
            for idx, prompt in enumerate(prompts)
        }
        for future in as_completed(futures):
            idx = futures[future]
            try:
                verdicts[idx] = parse_verdict(future.result())
            except Exception as exc:  # noqa: BLE001 - record, never abort
                verdicts[idx] = {
                    "coverage": None,
                    "uncovered_requirements": [],
                    "reasoning": "",
                    "confidence": None,
                    "error": f"request failed: {exc}",
                }
            completed += 1
            sys.stderr.write(render_progress(completed, total))
            sys.stderr.flush()
    if total:
        sys.stderr.write("\n")

    out_rows = [merge_row(row, verdicts[idx]) for idx, row in enumerate(rows)]
    write_jsonl(args.output, out_rows)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
