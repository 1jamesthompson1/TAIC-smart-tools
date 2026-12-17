# Agent evals with Promptfoo

Cases live in `evals/cases/`. Promptfoo runs the real assistant, applies
deterministic assertions and LLM rubrics, and shows results in a web UI.

```
promptfooconfig.yaml   # provider + judge + test file
evals/
  cases/               # golden cases
  provider.py          # runs the real Assistant
  judge_provider.py    # reuses Azure Entra auth for llm-rubric
  assertions.py        # deterministic tool/citation checks
```

## Setup

This suite uses [Promptfoo](https://promptfoo.ai/) and should be all setup given the `uv sync --dev` has been run.

In the main checkout, `.env` and `vectordb` already exist. In a worktree, copy
`.env` and point `VECTORDB_PATH` at the main checkout's vector DB:

```bash
cp /path/to/main/checkout/.env .
# edit the copied .env:
# VECTORDB_PATH=/absolute/path/to/main/checkout/vectordb
```

`.env` is gitignored, so the copy stays local.

## Run

```bash
# Check config and provider paths without spending model tokens
npx promptfoo@latest validate -c promptfooconfig.yaml

# Fresh run (cache off is important for latency assertions)
npx promptfoo@latest eval -c promptfooconfig.yaml --no-cache

# Web UI: results, side-by-side outputs, assertion reasons, metrics, diffs
npx promptfoo@latest view
```

Use `--repeat 3` when you want majority behaviour for a release check:

```bash
npx promptfoo@latest eval -c promptfooconfig.yaml --no-cache --repeat 3
```


Rerunning a single eval ID is useful for debugging a failing case:
```bash
npx promptfoo@latest eval -c promptfooconfig.yaml --no-cache --filter-failing <eval-id>
```

## The four metrics

Every case uses the same `metric:` names, so Promptfoo shows them as named
scores in the UI and in `namedScores` exports:

| Metric | Assertions |
|---|---|
| `found` | `icontains` for each required report ID; citation-grounding Python assertion |
| `efficiency` | latency budget; tool-call budget; no-redundancy rubric |
| `process` | retrieval-tool assertion; retrieval-strategy rubric |
| `answer` | report and event description rubric; groundedness/overclaim rubric; citations/concision rubric |

A case fails if a required ID is missing, a cited ID never appeared in a tool
result, the agent used no retrieval tool, the time/tool budget is exceeded, or
the judge rubric fails.

## Adding a case

Add a block to `evals/cases/fume_events.yaml` (or a new YAML file, then point
`tests:` at it in `promptfooconfig.yaml`):

```yaml
- description: my-case
  vars:
    query: |
      The exact user prompt.
    expected_answer: |
      - REPORT-ID: the fact or outcome that must be present.
    forbidden_claims: |
      - A claim that must not appear.
  assert:
    - type: icontains
      value: REPORT-ID
      metric: found
    - type: python
      value: file://evals/assertions.py:check_citations
      metric: found
    - type: python
      value: file://evals/assertions.py:check_retrieval
      metric: process
    - type: python
      value: file://evals/assertions.py:check_tool_budget
      metric: efficiency
    - type: latency
      threshold: 300000
      metric: efficiency
    - type: llm-rubric
      metric: answer
      weight: 3
      threshold: 0.7
      value: |
        The answer must cover:
        {{expected_answer}}
        ...
```

Guidelines:

- Put enforceable checks in assertions; use `llm-rubric` only for semantics.
- Grade against facts, not exact wording.
- Keep one case per real user query.
- Keep `expected_answer` and `forbidden_claims` in `vars` so the judge can use
  them; they are not sent to the agent because the prompt is only `{{query}}`.

## Expected answer vs forbidden claims

Every case has two lists:

- **`expected_answer`** — the content a good answer must contain. It can be a
  fact checklist or prose; the judge checks coverage, not exact wording.
- **`forbidden_claims`** — what the model must not say. Use this for known
  mistakes, common hallucinations, overclaims, or tempting-but-wrong answers.

They catch different failures:

- A complete answer that overclaims fails `forbidden_claims` while passing
  `expected_answer`.
- A cautious but incomplete answer passes `forbidden_claims` while failing
  `expected_answer`.


## Azure auth

`judge_provider.py` uses the app's `get_openai_client`, so `llm-rubric` uses
the same `DefaultAzureCredential` / `az login` flow as the app. No separate
Azure OpenAI API key is needed.

`EVAL_JUDGE_MODEL` overrides the judge model; it defaults to `OPENAI_MODEL`.

## Tracing

`promptfooconfig.yaml` starts Promptfoo's OTLP receiver on port `4318`.
`evals/provider.py` exports the same OpenTelemetry/Agent Framework spans used by
the app and sets `TAIC_TRACE_ROOT=0` so `AssistantTurn` joins Promptfoo's trace
instead of starting a new root.

View them in `promptfoo view` under the result's **Traces** tab. The eval
provider suppresses the app's `APPLICATIONINSIGHTS_CONNECTION_STRING is not
set` warning because, during evals, traces go to Promptfoo instead.

## Notes and limits

- Promptfoo caches by default. `evaluateOptions.cache: false` is set in the
  config, and `--no-cache` is recommended for every fresh eval.
- Provider metadata contains top-level executor calls, so the case accepts
  either `search` or `delegate_analysis`. The Traces tab shows the nested
  delegate/tool spans through OpenTelemetry.
