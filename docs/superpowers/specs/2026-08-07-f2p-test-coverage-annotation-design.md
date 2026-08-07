# F2P Test-Coverage Annotation — Design

## Goal

Add an independent annotation dimension to `SWE-rebench-V2-python-annotated.jsonl`
recording whether each instance's `problem_statement` covers the behavior
exercised by its FAIL_TO_PASS (F2P) tests. When the statement does not fully
cover the tested behavior, an agent solving from the statement alone cannot
produce a patch that passes all F2P tests.

Scope: **annotation only**. No rewriting of problem statements in this task.
The verdict + list of uncovered requirements produced here is what would later
gate and inform a separate rewrite step (mirroring the existing
`has_new_tested_api` → `-rewrite.jsonl` pattern).

## Relationship to existing pipeline

- The existing `has_new_tested_api` flow catches only "a new public API is
  tested but not mentioned." This dimension is broader: whether the tested
  *behavior* (error/message strings, specific return values, edge cases, as well
  as API names/signatures) is covered by the statement.
- `meta_info.j2` already emits related classifications (B2 IMPLICIT_NAMING, B4
  AMBIGUOUS_SPEC), but those are a multi-purpose RL-validity classifier. This is
  a focused, standalone coverage judgment applied to every row.
- This annotation is **orthogonal** to `has_new_tested_api`; it does not modify
  or depend on that field.

## Components

### 1. Prompt template — `prompts/annotations/test_coverage.j2`

Inputs (Jinja vars): `repo`, `problem_statement`, `patch`, `test_patch`,
`FAIL_TO_PASS`.

The model is instructed to:
1. Extract the concrete requirements the F2P tests assert — error/message
   strings, specific return values, API names/signatures, edge cases.
2. Check each requirement against what the `problem_statement` states or lets a
   solver reasonably infer.
3. Return a JSON verdict.

Output JSON contract:

```json
{
  "reasoning": "3-5 sentences",
  "coverage": "covered | partially_covered | not_covered",
  "uncovered_requirements": ["specific things tests demand but the statement omits"],
  "confidence": 0.0
}
```

### 2. Script — `scripts/annotate_test_coverage.py`

JSONL-in / JSONL-out. Reads the dataset, renders the template per row, calls an
OpenAI-compatible API in parallel (`ThreadPoolExecutor`), parses the JSON
verdict, merges it into each row under a namespaced field:

```json
"test_coverage": {
  "coverage": "covered | partially_covered | not_covered | null",
  "uncovered_requirements": [...],
  "reasoning": "...",
  "confidence": 0.0,
  "error": null
}
```

Rows whose response fails to parse get `coverage: null` and `error` populated so
nothing is silently dropped.

CLI (mirrors `annotation_script.py`; no env-var fallback):

- `--input` — input JSONL (default: `SWE-rebench-V2-python-annotated.jsonl`)
- `--output` — output JSONL (default:
  `SWE-rebench-V2-python-annotated-test-coverage.jsonl`)
- `--prompt-template` — default `prompts/annotations/test_coverage.j2`
- `--model`, `--api-base`, `--api-key` — required when sending
- `--max-workers` — default 50
- `--n-limit` — cap rows processed (for smoke runs)
- `--send` — actually call the API (consistent with existing script's opt-in
  send); without it, render-only for inspection.

Progress bar to stderr matching the existing script.

## Data flow

JSONL row → render template → API call → parse `{...}` from response → merge
`test_coverage` field → write JSONL row-for-row.

## Error handling

- Per-row try/except around the API call (like `request_one`).
- JSON parse failures captured into the row's `test_coverage.error` field rather
  than aborting the run.
- Output is a straight row-for-row map. Resume-from-existing is intentionally
  out of scope (YAGNI); can be added later if run size warrants.

## Testing

- Unit test feeding a known row + a canned model response through the
  parse/merge logic (no live API).
- `--n-limit 3` smoke run for manual eyeballing.
- No real API calls in automated tests.

## Decisions locked

- New independent dimension (not extending `has_new_tested_api`).
- Instance-level verdict (not per-test-group or per-test).
- Annotation only (no rewrite).
- Dedicated JSONL-native script (not reusing `annotation_script.py`).
- CLI flags only, no env-var fallback.
- Field name `test_coverage`; three-value `coverage` label; default output
  `SWE-rebench-V2-python-annotated-test-coverage.jsonl`.
