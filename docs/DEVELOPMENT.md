# Development

## Setup

```bash
python3.12 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,ui]"            # add ,azure for the Azure SDKs, ,local-rerank for the cross-encoder
cp .env.example .env                  # set AEGIS_AUTH__LOCAL_JWT_SECRET
```

## Everyday commands

```bash
uvicorn app.main:app --reload                       # API on :8000, docs at /docs
cd frontend && streamlit run Home.py                # console on :8501
python -m app.mcp --transport streamable-http       # MCP on :8001
python scripts/seed_demo.py                         # load the demo documents through the API
pytest                                              # all tests, offline
pytest -m "not integration"                         # unit tests only
ruff check . && ruff format --check . && mypy app   # lint and types
bandit -c pyproject.toml -r app                     # static security checks
aegis-eval --llm none --embeddings hashing          # offline evaluation
```

## Tests

- `tests/unit/` – one file per area (config/validation, ingestion, retrieval, generation,
  security, memory isolation, tools/planner, agents, LLM provider/LLMOps, evaluation).
- `tests/integration/` – through the HTTP API with `TestClient`, and the MCP server with the
  SDK's in-memory client.
- Everything runs offline: in-memory vector store, hashing embeddings, SQLite in a temp
  directory, and either no model or `tests.helpers.FakeLLM`, which returns scripted
  responses and records what it was sent.
- Markers: `integration`, `ollama` (needs a running Ollama), `azure` (needs credentials).
  CI runs `-m "not ollama and not azure"`.

## CI/CD

- `.github/workflows/ci.yml`: lint, format, types, tests (3.11/3.12), offline evaluation,
  Bandit, pip-audit, Docker build + smoke test. Reproduce locally with the commands above.
- `.github/workflows/cd.yml`: publishes `ghcr.io/<owner>/aegis` on pushes to `main` and on
  `v*` tags. The Azure deploy job is opt-in (`AZURE_DEPLOY=true` repository variable plus OIDC
  secrets `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID` and variables
  `AZURE_RESOURCE_GROUP`, `AZURE_CONTAINER_APP`).
- Release: `git tag v0.1.0 && git push origin v0.1.0` publishes `ghcr.io/<owner>/aegis:0.1.0`.

## Adding things

**A tool.** Add input/output models and a handler in `app/agents/tools/document_tools.py`,
append a `ToolSpec` to `TOOLS` (permission, risk, referenceable outputs), add the name to
`AgentSettings.allowed_tools`, and teach the rule planner if it should be used without an
LLM. High-risk tools need a `preview_*` function for the approval request.

**A vector store.** Implement the `VectorStore` protocol in `app/rag/retrieval/vector_store.py`:
`query` must accept the readable `document_ids` and must return nothing for an empty list.
Register it in `build_vector_store`.

**A model provider.** If it speaks the OpenAI chat-completions API, it already works through
`openai_compatible`. Otherwise implement `LLMProvider.chat` and record calls in the ledger.

**An evaluation case.** Add it to `data/eval/dataset.json`, bump the dataset version, and
explain the change in the commit message. Never edit expected answers to raise a score.

## Conventions

- Business logic lives in services and engines; routes only translate HTTP.
- Every repository read takes a principal or explicit tenant/user ids.
- Raise `AegisError` subclasses with messages that are safe to show to the client.
- Adapted third-party code keeps a header naming its source; update `REUSE_ANALYSIS.md`
  and `THIRD_PARTY_NOTICES.md` when adding more.
- No secrets in code, tests or fixtures; test secrets are obviously fake.

## Screenshots for the README

```bash
pip install -e ".[screenshots]" && playwright install chromium
python scripts/seed_demo.py && python scripts/run_eval.py
python scripts/capture_screenshots.py --ui http://127.0.0.1:8501
```

Images land in `docs/screenshots/`. They are taken from the running app.
