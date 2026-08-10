# SWE-rebench-v2 builder

Tools and prompt templates used to build and evaluate SWE-rebench-v2 tasks for the paper. This repo covers:

- **Labeling prompts** used for annotations (PR description, meta info, interfaces, log parser tasks)
- **Dockerfile generation** (base images + per-task instance images)
- **Task evaluation** using generated instance images and log parsers

## How to Run Eval with Existing Docker Images

1. Using a local sample JSON for debugging:

```bash
python3 scripts/eval.py \
  --json sample.json \
  --max-workers 1 \
  --golden-eval \
  --report-json eval_report.json
```

2. Using the 20-task sample from Hugging Face:

```bash
python3 scripts/eval.py \
  --hf-dataset ibragim-bad/SWE-rebench-V2-sample \
  --hf-config default \
  --hf-split train \
  --max-workers 8 \
  --golden-eval \
  --report-json eval_report.json
```

## Repository layout

- `prompts/annotations/` — main labeling prompts (Jinja templates)
  - `pr_description.j2` — PR description generation prompt
  - `meta_info.j2` — meta info classification prompt
  - `interfaces.j2` — interface extraction prompt
- `prompts/installer/` — builder/installer prompts
  - `log_parser.j2` — log parser synthesis prompt
  - `base_dockerfile.j2` — base image generation prompt
  - `agent.j2` — installer agent prompt
- `prompts/issue_clarity_ablation/` — issue clarity ablation variants
- `combine.Dockerfile.j2` — Jinja template for per-task instance Dockerfiles
- `scripts/annotation_script.py` — render prompts from JSON to `prompt` / `meta_prompt`
- `scripts/build_base_images.py` — build base Docker images from `base_dockerfiles/`
- `scripts/build_instance_images.py` — render + build per-task images
- `scripts/eval.py` — run tasks in Docker and parse test logs
- `lib/agent/log_parsers.py` — parsers referenced by tasks
- `sample.json` — example task list
- `issue_based_tasks_sample.json` — issue-based task samples
- `pr_based_tasks_sample.json` — PR-based task samples

## Requirements

- Python 3.10+ recommended
- Docker
- Python deps:

```bash
pip install -r requirements.txt
```

Note: `openai` is required for the `--send` mode in `scripts/annotation_script.py`.

## Labeling prompt generation

Render both PR description prompt and meta prompt into a single JSON:

```bash
python3 scripts/annotation_script.py \
  --input sample.json \
  --prompt-template prompts/annotations/pr_description.j2 \
  --meta-template prompts/annotations/meta_info.j2 \
  --output rendered_prompts.json
```

The output keeps original fields and adds:
- `prompt` — rendered PR description prompt
- `meta_prompt` — rendered meta info prompt

Optional: send rendered prompts to OpenAI API and store responses:

```bash
python3 scripts/annotation_script.py \
  --input sample.json \
  --prompt-template prompts/annotations/pr_description.j2 \
  --meta-template prompts/annotations/meta_info.j2 \
  --output rendered_prompts.json \
  --send \
  --field both \
  --model gpt-4.1-mini \
  --api-base https://api.openai.com/v1 \
  --api-key $OPENAI_API_KEY
```

Additional output fields when `--send` is used:
- `prompt_response` — OpenAI response (includes `raw`, `error`, and full response payload)
- `meta_prompt_response` — same for `meta_prompt` when `--field meta_prompt` or `--field both`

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

Verdicts are appended as each request completes, so an interrupted `--send`
run keeps its progress. Re-running the same command resumes: rows with a
**successful** verdict already in the output are skipped, while rows whose
prior verdict recorded an `error` (e.g. a JSON decode failure) are retried. A
retry appends a fresh row, so the output can briefly hold two rows for one
`instance_id`. Collapse to the last row per instance with:

```bash
python3 scripts/annotate_test_coverage.py \
  --output SWE-rebench-V2-python-annotated-test-coverage.jsonl \
  --dedupe
```

Note: `--send` never truncates the output file. To force a clean re-annotation
from scratch, delete the output file first.

### Per-test F2P coverage (partially_covered rows)

For rows judged `partially_covered`, a second stage identifies which individual
FAIL_TO_PASS tests the `problem_statement` covers, so the F2P set can be filtered
down to the solvable subset. It consumes the `test_coverage` output above,
processes only the `partially_covered` rows, and in one call per row asks the
model to return the covered test-id subset.

```bash
# Render-only (inspect prompts):
python3 scripts/annotate_f2p_coverage.py \
  --input SWE-rebench-V2-python-annotated-test-coverage.jsonl \
  --output SWE-rebench-V2-python-annotated-f2p-coverage.jsonl \
  --n-limit 5

# Send to an OpenAI-compatible API:
python3 scripts/annotate_f2p_coverage.py \
  --input SWE-rebench-V2-python-annotated-test-coverage.jsonl \
  --output SWE-rebench-V2-python-annotated-f2p-coverage.jsonl \
  --send --model <model> --api-base <url> --api-key <key> \
  --max-workers 50

# Re-annotate low-confidence rows once and keep the better result:
python3 scripts/annotate_f2p_coverage.py \
  --input SWE-rebench-V2-python-annotated-test-coverage.jsonl \
  --output SWE-rebench-V2-python-annotated-f2p-coverage.jsonl \
  --send --model <model> --api-base <url> --api-key <key> \
  --max-workers 50 --rerun-below 0.7
```

Each output row gains an `f2p_coverage` object:
`{ "covered_fail_to_pass": [<subset of FAIL_TO_PASS ids>], "reasoning": ..., "confidence": ..., "error": null }`.
The original `FAIL_TO_PASS` list is left untouched — the covered subset is a
non-destructive annotation; apply the filter downstream when you choose. Ids
returned by the model that are not in the row's `FAIL_TO_PASS` are dropped, and
the subset preserves the original F2P ordering. Incremental write, resume, and
`--dedupe` behave exactly as for `annotate_test_coverage.py`.

Because this prompt asks for a potentially long id list, malformed/unparsable
responses are retried in-process before a verdict is recorded. `--attempts`
(default 3) controls how many times each row is re-requested on an empty,
unparsable, or failed response; the first successful verdict wins, and the last
error is recorded only once attempts are exhausted. Cross-run resume still
retries any rows left with an `error`.

Multi-test judgments where the `problem_statement` covers some tests but not
others are genuinely harder, and the model reports lower `confidence` on them.
`--rerun-below <threshold>` re-annotates such a row one extra time when its
confidence is below the threshold and keeps the higher-confidence verdict (an
error verdict never displaces a successful one; ties keep the first). This is a
best-effort tie-break, not ground truth — there is no gold label to converge
toward, so treat low confidence primarily as a review signal.

### Apply the F2P coverage filter

Once rows carry `f2p_coverage`, produce the filtered dataset:

```bash
python3 scripts/apply_f2p_coverage.py \
  --input SWE-rebench-V2-python-annotated-f2p-coverage.jsonl \
  --output SWE-rebench-V2-python-f2p-covered.jsonl
```

This keeps only rows whose `f2p_coverage.covered_fail_to_pass` is a non-empty
list (error verdicts and empty subsets are dropped). For each kept row the
original F2P set is preserved under `ORIGINAL_FAIL_TO_PASS` and `FAIL_TO_PASS`
is narrowed to the covered subset; all other fields are left untouched.

## Build base Docker images

Use the prebuilt Dockerfiles under `base_dockerfiles/`:

```bash
python3 scripts/build_base_images.py --dockerfiles-dir base_dockerfiles
```

## Build per-task Docker images

Render and build instance images for all tasks in `sample.json`:

```bash
python3 scripts/build_instance_images.py \
  --json sample.json \
  --template combine.Dockerfile.j2 \
  --output-dir dockerfiles
```

Optional flags:
- `--base-image-registry` for base image registry prefix
- `--image-registry` and `--tag-prefix` for instance image tags

## Run evaluation on all tasks (sample.json)

This runs each task with some predicted patches in its instance Docker image, applies patches, runs tests, and parses logs:

```bash
python3 scripts/eval.py --json sample.json --patches patches.json
```

Notes:
- Instance image tag is derived from each `instance_id`.
- Ensure you built the instance images first (see above).
- Logs are saved as `<instance_id>_log.txt` in the repo root.

## Prompts used for labeling

Primary prompts live in `prompts/annotations/`:
- `pr_description.j2` — PR description generation
- `meta_info.j2` — meta classification (A/B codes + difficulty)
- `interfaces.j2` — interface extraction tied to tests

Installer/build prompts live in `prompts/installer/`:
- `log_parser.j2` — log parser synthesis
- `base_dockerfile.j2` — base image generation
- `agent.j2` — installer agent prompt

Issue clarity ablations are under `prompts/issue_clarity_ablation/`:
- `verified.j2`, `verified_plus.j2`, `verified_extra.j2`, `spice.j2`, `rebench_v1.j2`

# Citation

```bibtex
@misc{badertdinov2026swerebenchv2languageagnosticswe,
      title={SWE-rebench V2: Language-Agnostic SWE Task Collection at Scale}, 
      author={Ibragim Badertdinov and Maksim Nekrashevich and Anton Shevtsov and Alexander Golubev},
      year={2026},
      eprint={2602.23866},
      archivePrefix={arXiv},
      primaryClass={cs.SE},
      url={https://arxiv.org/abs/2602.23866}, 
}
