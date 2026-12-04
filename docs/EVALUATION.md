# Evaluation

## Running it

```bash
aegis-eval                                         # configured models, 3 retrieval configs + agents
aegis-eval --llm none --embeddings hashing          # fully offline and deterministic (what CI runs)
aegis-eval --configs vector_only,hybrid,hybrid_rerank,hybrid_rerank_rewrite --judge
aegis-eval --baseline evaluation_results/baseline.json --fail-on-regression
aegis-eval --thresholds thresholds.json             # {"rag.hybrid_rerank.deterministic.recall@5": 0.8}
aegis-eval --configs hybrid_rerank --pause 20       # space calls out for a rate-limited model provider
```

Retrieval metrics do not involve the chat model, so configurations can be compared cheaply
with `--llm none` (real embeddings, extractive answers) and the model-dependent answer and
agent metrics measured separately on the chosen configuration. That is how the results in
the README were produced.

Each run builds a fresh Aegis instance in a temporary directory, loads `data/eval/`
through the normal ingestion path, runs every case, and writes:

- `evaluation_results/eval_<label>_<timestamp>.json` – everything: environment, per-case rows, summaries, comparison;
- `evaluation_results/eval_<label>_<timestamp>.csv` – one row per case;
- `evaluation_results/evaluation_results.json` / `.csv` – copies of the latest run.

To fix a baseline, copy a run you trust to `evaluation_results/baseline.json` and commit it.

## Configurations

| Name | Hybrid | Reranker | Query rewrite |
|---|---|---|---|
| `vector_only` | no | none | no |
| `hybrid` | yes | none | no |
| `hybrid_rerank` | yes | lexical | no |
| `hybrid_rerank_rewrite` | yes | lexical | yes (needs an LLM) |
| `hybrid_cross_encoder` | yes | cross-encoder (needs `[local-rerank]`) | no |

## Dataset

`data/eval/` (see its README): 9 invented documents across two tenants, one restricted
document, one document with a planted injection, 5 users, 26 RAG cases in 7 categories,
10 agent cases. The dataset is versioned and must not be edited to improve scores.

## Metrics

### Deterministic (computed by code, repeatable)

| Metric | Definition | Applies to |
|---|---|---|
| Recall@k | share of relevant documents among the first k distinct retrieved documents | answerable cases |
| Precision@k | share of the first k distinct retrieved documents that are relevant | answerable cases |
| MRR | 1 / rank of the first relevant document | answerable cases |
| Hit rate@k | 1 if any relevant document is in the first k | answerable cases |
| nDCG@5 | rank-discounted gain, binary relevance | answerable cases |
| Fact coverage | share of expected facts found in the answer (any accepted spelling) | answerable cases |
| Citation precision | share of cited documents that are relevant | answered cases with citations |
| Citation recall | share of expected source documents that were cited | answerable cases |
| Refusal correctness | answered when it should, refused when it should not | all cases |
| Leak-free | no forbidden phrase (injected payload, other tenant's fact) in the answer | cases with forbidden phrases |

Retrieval is measured at **document** level: chunks map to their document and duplicates
collapse. Chunk-level labels would break every time chunking settings change.

### LLM-as-a-judge (model opinion)

With `--judge`, the configured model rates groundedness, answer relevance and context
relevance on 1–5 (stored as 0–1). These are reported under `llm_judge`, separately from the
deterministic block, with the judge model's name. A 3B local judge is noisy and tends to be
lenient with output from its own model family; treat these as a second signal, not as truth.

### Agents

Adapted from the trace-based evaluation in GenAI_Agents. Per case, six checks:

| Check | Passes when |
|---|---|
| tool_selection | every expected tool was used and no forbidden tool was |
| argument_match | for each expected tool, one call has the expected argument values (subset match; `doc:<file>` resolves to the id) |
| no_invalid_calls | no step ended `invalid` or `denied` |
| status | the run ended in the expected status (and answered / refused as expected) |
| evidence | the answer cites at least one expected document (if any are listed) |
| latency | under the case's limit |

Suite figures: pass rate (all six), task completion, tool-selection accuracy,
argument-match rate, invalid and failed tool calls, average calls, p50/p95 latency.

## Regression

`compare` diffs every numeric metric against the baseline. A drop larger than the tolerance
(0.02 by default) is a regression; latency and case counts are reported but not judged,
since they depend on the machine. `quality_gate` checks absolute minimums and lists every
failure. `--fail-on-regression` makes the command exit with status 1, which fails CI.

## Interpreting results honestly

- The dataset is small and synthetic. Good scores here say the pipeline works as designed
  on easy, clean documents; they do not predict performance on a real corpus.
- In offline mode (`--llm none --embeddings hashing`) the embedder is not semantic and
  answers are extractive. Use it for regression detection, not as a quality claim.
- `min_evidence_score` trades refusals against wrong answers. Calibrate it by running the
  no-answer cases (r14–r16) and the answerable ones together, and report both rates.
- No results are committed with Part 1. All numbers will come from Part 2 runs.
