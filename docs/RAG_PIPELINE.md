# RAG pipeline

## Ingestion

```mermaid
flowchart LR
    U[upload] --> V{validate<br/>name · size · signature}
    V -->|bad| X[413 / 415 / 422]
    V --> H{sha256 seen<br/>in tenant?}
    H -->|yes| C[409 with existing id]
    H --> EX[extract text<br/>PDF per page · DOCX · TXT · MD]
    EX --> CH[chunk: word windows<br/>keep page numbers]
    CH --> SC[scan each chunk<br/>for injected instructions]
    SC --> EM[embed 'name + chunk']
    EM --> DB[(rows: document + chunks)]
    DB --> VS[(vector store)]
    VS --> BM[invalidate BM25 for tenant]
```

- **Validation** trusts content, not extensions: `%PDF-` for PDF, a ZIP containing
  `word/document.xml` (with a size and ratio limit against zip bombs) for DOCX, UTF-8
  without NUL bytes for text.
- **Chunk metadata**: `chunk_id` (`<document_id>:<index>`), `document_id`, `document_name`,
  `source`, `page_number` (PDF), tenant, visibility, ingestion time, injection score.
- **Embedding text** is the document name followed by the chunk, so a chunk that never
  repeats the subject ("It must be 14 characters") still matches queries about it.
- **Update**: `replace=true` with the same file name keeps the id, bumps `version` and
  replaces chunks and vectors. **Delete** removes vectors, chunks and the row.
- If indexing fails after the rows are written, the rows are deleted again.

## Retrieval

```mermaid
flowchart TB
    Q[question] --> A[readable document ids<br/>for this principal]
    A --> F{user document filters?}
    F --> X[expand queries<br/>rewrite · multi-query (LLM, optional)]
    X --> L{{for each query}}
    L --> VE[vector search<br/>k = candidate_k, ids only]
    L --> KW[BM25 search<br/>ids only]
    VE --> FU[fusion<br/>weighted min-max or RRF]
    KW --> FU
    FU --> M[merge queries: best score per chunk]
    M --> FI[filters: page · threshold · keywords · diversity]
    FI --> RR[rerank: lexical · cross-encoder · LLM · none]
    RR --> CW[context window ± n chunks]
    CW --> IR[redact injected spans]
    IR --> OUT[top_k passages + trace]
```

| Strategy | Code | Origin |
|---|---|---|
| Vector search | `retrieval/chroma_store.py`, `azure_search_store.py`, `vector_store.py` | new |
| BM25 | `retrieval/keyword.py` | idea from RAG_Techniques `create_bm25_index`, better analyser |
| Weighted fusion | `retrieval/fusion.py` | RAG_Techniques `fusion_retrieval`, two bugs fixed |
| RRF | `retrieval/fusion.py` | new (Cormack et al., 2009) |
| Query rewrite / step-back / decomposition / multi-query | `query/transformations.py` | RAG_Techniques `query_transformations.py` |
| Metadata, threshold, keyword, diversity filters | `retrieval/filters.py` | RAG_Techniques `multi_faceted_filtering.py` |
| Context window | `retrieval/context_window.py` | RAG_Techniques `context_enrichment_window_around_chunk.py` |
| Rerankers | `reranking/` | cross-encoder and LLM from RAG_Techniques `reranking.py`; lexical new |

### The two fusion fixes

The original `fusion_retrieval` builds `all_docs` with an empty-query similarity search,
`bm25_scores` in corpus order and `vector_scores` in similarity order, then adds them
position by position. Those three orders differ, so a vector score can be added to another
chunk's BM25 score. Aegis keys every score by chunk id. The original also divides by
`max - min` without a guard; equal scores now normalise to 1.0 (or 0.0 if all are zero).
`tests/unit/test_retrieval.py` covers both.

### Scores and thresholds

| Score | Range | Meaning |
|---|---|---|
| `vector` | 0–1 | cosine similarity (negative clipped to 0) |
| `bm25` | ≥ 0 | raw BM25 |
| `fused` | 0–1 | relative to the other candidates of the same query |
| `lexical` / `cross_encoder` / `llm` | 0–1 | absolute match of this passage to the query |

`min_evidence_score` is compared with the final score. With a reranker that is an absolute
score; with `reranker=none` it is the fused score, which is relative, so the gate is
weaker. The evaluation runner is the way to pick the threshold (see EVALUATION.md).

With Azure AI Search, keyword and vector search run in one request (`supports_native_hybrid`),
Aegis skips its own BM25 and fusion, and the semantic ranker's 0–4 score is divided by 4.

## Generation

1. **Gate**: no passages, or best score below the threshold → refusal, no model call.
2. **Prompt**: a fixed system prompt (security rules first), then numbered sources, each
   inside `<untrusted_document id="…">`, then the question.
3. **Output** (JSON): `answer` with `[n]` markers, `answered`, `citations[{marker, quote}]`, `confidence`.
4. **Verification** (`citations/validator.py`): each marker must match a source, each quote
   must be ≥ 8 characters and appear verbatim in that source, and every marker in the text
   needs a verified quote. On failure the model gets one chance to fix it; then Aegis refuses.
5. **Output guard**: removes images, links and bare URLs, replaces system-prompt leaks,
   redacts credential-like strings.

The response separates **evidence** (`citations` with exact quotes, `evidence` with the
passages and their scores) from the **generated conclusion** (`answer`). The prompt asks
the model to mark inferences with "This is an inference:".

Without a model (`llm.provider=none`), the generator picks the sentences that best cover
the question's terms and cites them. `generation_mode` is `"extractive"`.

## Configuration

| Setting | Default | Notes |
|---|---|---|
| `chunking.chunk_size` / `chunk_overlap` | 180 / 30 words | |
| `retrieval.top_k` | 8 | passages returned |
| `retrieval.candidate_k` | 24 | per retriever, before fusion |
| `retrieval.hybrid` | true | |
| `retrieval.fusion` / `alpha` | weighted / 0.5 | alpha = vector weight |
| `retrieval.reranker` / `rerank_top_n` | lexical / 5 | |
| `retrieval.similarity_threshold` | 0.0 | drop candidates below |
| `retrieval.min_evidence_score` | 0.3 | refuse below |
| `retrieval.query_rewrite` / `multi_query` | false / false | need an LLM |
| `retrieval.context_window_neighbors` | 0 | |
| `retrieval.diversity_threshold` | 0.95 | cosine, near-duplicate removal |

Every one of these except chunking can be overridden per request in `options`, and
metadata filters (`document_id`, `document_name`, `source`, `content_type`, `tags`,
`page_number`) go in `filters`. Security fields cannot be used as filters.
