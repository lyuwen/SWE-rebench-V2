# F2P Test-Coverage Annotation Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a dedicated JSONL-native annotation script that judges, per instance, whether the `problem_statement` covers the behavior exercised by the FAIL_TO_PASS tests, writing the verdict into a new `test_coverage` field.

**Architecture:** A new Jinja prompt template (`prompts/annotations/test_coverage.j2`) defines the model contract. A new script (`scripts/annotate_test_coverage.py`) reads the dataset JSONL, renders the template per row, optionally calls an OpenAI-compatible API in parallel, parses the JSON verdict, and merges it into each row as `test_coverage`. Verdict parsing and row merging are pure functions kept import-light so they are unit-testable without the `openai` package.

**Tech Stack:** Python 3.10+, `jinja2` (StrictUndefined), `openai` (only for `--send`), `concurrent.futures.ThreadPoolExecutor`, `pytest` for tests.

## Global Constraints

- Python 3.10+.
- Only dependencies allowed: `jinja2`, `openai` (already in `requirements.txt`). Do not add new deps.
- CLI flags only for API config — no environment-variable fallback.
- `--send` is opt-in; without it the script renders + writes rows with no `test_coverage` populated (render-only inspection mode).
- Output must be row-for-row JSONL; never silently drop a row. Parse/API failures go into `test_coverage.error` with `coverage: null`.
- Field name is exactly `test_coverage`. Coverage label is one of `covered | partially_covered | not_covered` (or `null` on failure).
- `openai` must NOT be imported at module top level — import it lazily inside the send path so the parse/merge functions and tests run without it installed.

---

### Task 1: Prompt template

**Files:**
- Create: `prompts/annotations/test_coverage.j2`

**Interfaces:**
- Consumes: nothing.
- Produces: a Jinja template whose undeclared variables are exactly `repo`, `problem_statement`, `patch`, `test_patch`, `FAIL_TO_PASS`. The script's renderer (Task 3) relies on this variable set.

- [ ] **Step 1: Write the template**

Create `prompts/annotations/test_coverage.j2` with this exact content:

```jinja
You are auditing a software-engineering task for solvability.

## Context
An agent will be given only the ISSUE_TEXT (problem statement) and asked to
produce a patch. Its patch is accepted only if every FAIL_TO_PASS test passes.
Your job is to judge whether the ISSUE_TEXT contains (or lets a competent
engineer reasonably infer) everything the FAIL_TO_PASS tests require.

## Decision Process
1. From the TEST_PATCH and FAIL_TO_PASS list, extract the concrete requirements
   the tests assert: exact error/message strings, specific return values or
   output formats, new API names and signatures, and edge cases.
2. For each requirement, decide whether the ISSUE_TEXT states it or a competent
   engineer could reasonably infer it from the ISSUE_TEXT alone (NOT from the
   golden patch).
3. A requirement is "uncovered" if passing the test depends on a detail that is
   neither stated nor reasonably inferable from the ISSUE_TEXT — e.g. an exact
   error string, a specific method/attribute name, or a magic output value that
   only appears in the golden patch or the tests.

## Labels
- "covered": all tested requirements are stated or clearly inferable.
- "partially_covered": the core intent is present but some tested requirements
  (specific strings, names, values, edge cases) are not stated or inferable.
- "not_covered": the ISSUE_TEXT does not convey what the tests require; a
  solver working from it alone could not pass the FAIL_TO_PASS tests.

## Output (JSON only, no prose outside the JSON)
```json
{
  "reasoning": "3-5 sentences: what the tests require, and what the statement does or does not convey",
  "coverage": "covered | partially_covered | not_covered",
  "uncovered_requirements": ["specific things the tests demand but the statement omits; empty list if covered"],
  "confidence": 0.0
}
```

---

## Inputs

**REPO**: {{ repo }}

**ISSUE_TEXT**:
```
{{ problem_statement }}
```

**FAIL_TO_PASS**:
```
{{ FAIL_TO_PASS }}
```

**TEST_PATCH**:
```
{{ test_patch }}
```

**GOLDEN PATCH** (reference only — do NOT treat its details as part of the ISSUE_TEXT):
```
{{ patch }}
```
```

- [ ] **Step 2: Verify the template's variables**

Run:
```bash
python3 -c "
from jinja2 import Environment, meta
t=open('prompts/annotations/test_coverage.j2').read()
print(sorted(meta.find_undeclared_variables(Environment().parse(t))))
"
```
Expected output:
```
['FAIL_TO_PASS', 'patch', 'problem_statement', 'repo', 'test_patch']
```

- [ ] **Step 3: Commit**

```bash
git add prompts/annotations/test_coverage.j2
git commit -m "feat: add test_coverage annotation prompt template"
```

---

### Task 2: Verdict parsing + row merge (pure functions, TDD)

**Files:**
- Create: `scripts/annotate_test_coverage.py`
- Test: `tests/test_annotate_test_coverage.py`

**Interfaces:**
- Consumes: nothing.
- Produces:
  - `parse_verdict(raw: str) -> dict` — extracts the first JSON object from a
    model response string and normalizes it to keys
    `{"coverage": str|None, "uncovered_requirements": list, "reasoning": str, "confidence": float|None, "error": str|None}`.
    On any parse/validation failure returns `{"coverage": None, "uncovered_requirements": [], "reasoning": "", "confidence": None, "error": "<reason>"}`.
  - `merge_row(row: dict, verdict: dict) -> dict` — returns a new dict equal to
    `row` plus key `"test_coverage"` set to `verdict`. Does not mutate `row`.

- [ ] **Step 1: Write the failing tests**

Create `tests/test_annotate_test_coverage.py`:

```python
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run: `python3 -m pytest tests/test_annotate_test_coverage.py -v`
Expected: FAIL — `ModuleNotFoundError: No module named 'annotate_test_coverage'` (or AttributeError once the file exists but functions don't).

- [ ] **Step 3: Write the minimal implementation**

Create `scripts/annotate_test_coverage.py` with ONLY the parsing/merge logic and imports needed for it (no `openai` import at top level):

```python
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
```

- [ ] **Step 4: Run tests to verify they pass**

Run: `python3 -m pytest tests/test_annotate_test_coverage.py -v`
Expected: PASS (5 passed).

- [ ] **Step 5: Commit**

```bash
git add scripts/annotate_test_coverage.py tests/test_annotate_test_coverage.py
git commit -m "feat: add test_coverage verdict parsing and row merge"
```

---

### Task 3: IO, rendering, CLI, and send loop

**Files:**
- Modify: `scripts/annotate_test_coverage.py`
- Test: `tests/test_annotate_test_coverage.py`

**Interfaces:**
- Consumes: `parse_verdict`, `merge_row` (Task 2).
- Produces:
  - `read_jsonl(path) -> list[dict]` and `write_jsonl(path, rows) -> None`.
  - `get_template_vars(template_text: str) -> set[str]`.
  - `render_template(records: list[dict], template_text: str, template_vars: set[str]) -> list[str]` — raises `KeyError` listing missing fields for a record (same contract as `annotation_script.py`).
  - `main() -> int` — argparse CLI described in the spec.

- [ ] **Step 1: Write the failing tests (append to the test file)**

Append to `tests/test_annotate_test_coverage.py`:

```python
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
```

- [ ] **Step 2: Run to verify failure**

Run: `python3 -m pytest tests/test_annotate_test_coverage.py -v`
Expected: FAIL — `AttributeError: module 'annotate_test_coverage' has no attribute 'read_jsonl'`.

- [ ] **Step 3: Implement IO + rendering helpers**

Add these to `scripts/annotate_test_coverage.py` (below the existing functions; add `import sys` and `from pathlib import Path` and `from jinja2 import Environment, StrictUndefined, meta` to the imports at the top — `jinja2` is an allowed dep):

```python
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
```

- [ ] **Step 4: Run to verify the helper tests pass**

Run: `python3 -m pytest tests/test_annotate_test_coverage.py -v`
Expected: PASS (9 passed).

- [ ] **Step 5: Implement the send loop + `main()` (append to the script)**

`request_one` imports `openai` lazily so the module still imports without it:

```python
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
```

- [ ] **Step 6: Verify the module still imports without `openai` and full suite passes**

Run:
```bash
python3 -c "import sys; sys.path.insert(0,'scripts'); import annotate_test_coverage; print('import ok')"
python3 -m pytest tests/test_annotate_test_coverage.py -v
```
Expected: `import ok` then all tests PASS.

- [ ] **Step 7: Render-only smoke run (no API)**

Run:
```bash
python3 scripts/annotate_test_coverage.py --n-limit 3 --output /tmp/tc-smoke.jsonl
wc -l /tmp/tc-smoke.jsonl
head -1 /tmp/tc-smoke.jsonl | python3 -c "import sys,json; print('test_coverage' in json.loads(sys.stdin.read()))"
```
Expected: `3 /tmp/tc-smoke.jsonl`, and `False` (render-only mode does not add `test_coverage`).

- [ ] **Step 8: Commit**

```bash
git add scripts/annotate_test_coverage.py tests/test_annotate_test_coverage.py
git commit -m "feat: add JSONL IO, rendering, and send loop for test_coverage annotation"
```

---

### Task 4: Documentation

**Files:**
- Modify: `README.md`

**Interfaces:**
- Consumes: the completed script (Task 3).
- Produces: nothing code-facing.

- [ ] **Step 1: Add a README section**

In `README.md`, after the existing "Labeling prompt generation" section, add:

```markdown
## FAIL_TO_PASS coverage annotation

Annotate whether each instance's `problem_statement` covers the behavior its
FAIL_TO_PASS tests require. Render-only (inspect prompts):

```bash
python3 scripts/annotate_test_coverage.py \
  --input SWE-rebench-V2-python-annotated.jsonl \
  --output SWE-rebench-V2-python-annotated-test-coverage.jsonl \
  --n-limit 5
```

Send to an OpenAI-compatible API and store verdicts:

```bash
python3 scripts/annotate_test_coverage.py \
  --input SWE-rebench-V2-python-annotated.jsonl \
  --output SWE-rebench-V2-python-annotated-test-coverage.jsonl \
  --send --model <model> --api-base <url> --api-key <key> \
  --max-workers 50
```

Each output row gains a `test_coverage` object:
`{ "coverage": "covered|partially_covered|not_covered|null", "uncovered_requirements": [...], "reasoning": ..., "confidence": ..., "error": null }`.
```

- [ ] **Step 2: Commit**

```bash
git add README.md
git commit -m "docs: document test_coverage annotation script"
```

---

## Notes for the implementer

- The current interpreter (`python3` = 3.14 via linuxbrew) may not have `jinja2`/`openai`/`pytest` installed. If `python3 -m pytest` fails with import errors, install into the working environment first: `pip install -r requirements.txt pytest` (or `python3 -m pip install jinja2 pytest`). Tests in Tasks 2-3 only need `jinja2` + `pytest`, never `openai`.
- Do not call the real API in any automated test. The `--send` path is exercised only by the manual render-only smoke run (Task 3, Step 7).
- Keep `openai` imported lazily inside `request_one`/`main` so the module and its tests import cleanly without the package.
