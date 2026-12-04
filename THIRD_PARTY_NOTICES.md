# Third-party notices

Aegis contains code adapted from the projects below. Each adapted file starts with a header
that names its source and says it was modified. See `REUSE_ANALYSIS.md` for the exact
functions and the changes made.

---

## RAG_Techniques

- Source: https://github.com/NirDiamant/RAG_Techniques
- Copyright: Nir Diamant
- License: custom non-commercial license ("Custom License Agreement"), see the repository's `LICENSE`.
- Terms that apply here: non-commercial use, modification and distribution are allowed if
  credit is given to Nir Diamant, the repository is linked, and changes are indicated.
  Commercial use requires written permission from the licensor. No endorsement is implied.
- Changes: the algorithms were rewritten without LangChain, and defects were fixed (see
  `REUSE_ANALYSIS.md`).
- Adapted into:
  - `app/rag/retrieval/fusion.py` (from `all_rag_techniques_runnable_scripts/fusion_retrieval.py`)
  - `app/rag/reranking/llm.py`, `app/rag/reranking/cross_encoder.py` (from `.../reranking.py`)
  - `app/rag/query/transformations.py` (from `.../query_transformations.py`)
  - `app/rag/retrieval/filters.py` (from `.../multi_faceted_filtering.py`)
  - `app/rag/retrieval/context_window.py` (from `.../context_enrichment_window_around_chunk.py`)
  - `app/evaluation/metrics/llm_judge.py` (judge prompt idea from `evaluation/evalute_rag.py`)

## GenAI_Agents

- Source: https://github.com/NirDiamant/GenAI_Agents
- Copyright: Nir Diamant
- License: custom non-commercial license ("Custom License Agreement"), same terms as above.
- Changes: notebook code moved into modules, persisted in SQL, wired into Aegis' tool registry.
- Adapted into:
  - `app/agents/approval.py` (from `all_agents_tutorials/human_in_the_loop_approval_agent.ipynb`)
  - `app/agents/planner.py` (plan checking from `all_agents_tutorials/plan_then_execute_from_scratch.ipynb`)
  - `app/llmops/cost_tracking.py` (cost formula from the same notebook)
  - `app/evaluation/metrics/agent.py`, `app/evaluation/agent_evaluator.py`, `app/evaluation/regression.py`
    (from `all_agents_tutorials/trace_based_agent_evaluation.ipynb`)

## awesome-llm-apps

- Source: https://github.com/Shubhamsaboo/awesome-llm-apps
- Copyright: Shubham Saboo and contributors
- License: Apache License 2.0 — https://www.apache.org/licenses/LICENSE-2.0
- Changes: extended with page numbers, tenant metadata and Aegis models; Pydantic AI removed.
- Adapted into:
  - `app/rag/chunking/chunker.py` (`chunk_text` from `rag_tutorials/agentic_typed_rag_pydanticai/rag.py`)
  - `app/rag/retrieval/text.py` (`_STOP_WORDS`, `_stem`, `_terms` from the same file)
  - `app/rag/embeddings/hashing.py` (`HashingEmbeddingBackend` from the same file)
  - `app/rag/citations/validator.py` (`_normalize_quote`, `_valid_citations`, `validate_grounded_answer`
    from `rag_tutorials/agentic_typed_rag_pydanticai/agent.py`)

```
Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
```

---

## Runtime dependencies

Aegis installs these packages from PyPI; they are not vendored. Main ones and their licenses:
FastAPI (MIT), Pydantic (MIT), Uvicorn (BSD-3), SQLAlchemy (MIT), openai (Apache-2.0),
LangGraph (MIT), mcp (MIT), ChromaDB (Apache-2.0), rank-bm25 (Apache-2.0), pypdf (BSD-3),
python-docx (MIT), PyJWT (MIT), structlog (MIT/Apache-2.0), OpenTelemetry (Apache-2.0),
azure-search-documents / azure-identity / azure-keyvault-secrets (MIT), Streamlit (Apache-2.0),
httpx (BSD-3), NumPy (BSD-3). Optional: sentence-transformers (Apache-2.0).
