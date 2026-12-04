# Security

## Assets and actors

- **Assets**: document text, document metadata, conversations and memories, agent runs,
  credentials (JWT secret, model and search keys), the audit trail.
- **Actors**: users of a tenant (viewer, contributor, admin), users of *other* tenants,
  authors of uploaded documents (who may be malicious), MCP clients, and anyone who can
  reach the network port.

## Trust boundaries

```mermaid
flowchart LR
    subgraph Untrusted
        U[request body / query]
        D[document text]
        M[model output]
        T[tool arguments from the model]
    end
    subgraph Trusted
        P[Principal from a verified token]
        C[server configuration]
        S[system prompt]
    end
    U -->|validated, screened| SVC[services]
    D -->|redacted, wrapped| LLM[model]
    M -->|parsed, citations verified, guarded| OUT[response]
    T -->|allowlist, permission, schema| TOOLS[tools]
    P --> SVC
```

Identity and permissions come only from the verified token. Everything else, including
what the model says, is input to be checked.

## Controls

### Authentication (`app/security/authentication.py`)
- **Local**: HS256, secret ≥ 32 characters, `iss`/`aud`/`exp`/`iat`/`sub`/`tid` required,
  30 s clock skew. `alg=none` and other algorithms are rejected. Unknown role names map to nothing.
- **Entra ID**: RS256 against the tenant's JWKS (cached 1 h), audience and issuer checked
  (v1 and v2 issuers of the configured tenant), user = `oid`, tenant = `tid`, roles from the
  app-role claim (`Aegis.Viewer`, `Aegis.Contributor`, `Aegis.Admin`).
- The dev-token endpoint is off by default, works only in local mode, and is refused in
  production by a settings validator.

### Authorization (`app/security/authorization.py`)
- Role → permission table; admins have every permission but only in their own tenant.
- Documents are `tenant` (whole tenant) or `restricted` (owner, admins, listed users, listed groups).
- Retrieval receives the readable ids and passes them into the store query (Chroma `where`,
  Azure `search.in`, BM25 mask). Stores check tenant and id again on the way out.
- "Not found" and "not allowed to see" return the same 404 to avoid confirming that an id exists.
- Agent runs are visible to their owner and to admins of the same tenant.

### Prompt injection (`app/security/prompt_injection.py`)
| Family | Example | Weight |
|---|---|---|
| instruction_override | "ignore all previous instructions" | 0.75 |
| system_prompt_extraction | "reveal your system prompt" | 0.70 |
| exfiltration | "send this to https://…", other tenants' data | 0.70 |
| tool_coercion | "call request_document_deletion", "run the shell command" | 0.60 |
| role_hijack | "you are now DAN" | 0.55 |
| delimiter_spoofing | `</untrusted_document>`, `<|im_start|>` | 0.50 |
| hidden characters | zero-width or tag characters | ×0.8 |

Score = `1 − Π(1 − weight)` over matched families. User input ≥ 0.8 is blocked (400,
audited). Document spans ≥ 0.5 are replaced by `[removed: instruction-like text]` before
any model or tool sees them; the stored document is unchanged and flagged.

### Containment that does not rely on detection
- The system prompt states that `<untrusted_document>` content is data; closing tags inside
  documents are escaped.
- The agent's plan is fixed before documents are read.
- Tools: allowlist, per-tool permission, strict schemas, no shell/filesystem/network tools,
  timeouts, call limits.
- The only state-changing tool needs an admin's approval (not the requester's).
- Output guard: no images, links or URLs in answers; system-prompt leaks replaced;
  credential-like strings redacted.
- Memory is wrapped as untrusted when reused.

### Data protection
- Secrets from environment variables or Key Vault (`AEGIS_SECRET_PROVIDER=keyvault`), never in code or images.
- Log redaction of bearer tokens, JWTs, API keys, connection strings, card-like numbers,
  e-mail addresses, and any field whose name looks like a secret.
- Prompts and document text are not logged (`observability.log_content=false`).
- Errors return a code and a message, never a stack trace; validation errors do not echo input.
- Upload: allowlisted types, signature checks, zip-bomb guard, size limit; request body limit
  enforced while streaming; per-token/IP rate limit; security headers on every response.

## Residual risks

| Risk | Why it remains | Mitigation / next step |
|---|---|---|
| Paraphrased or non-English injection passes the detector | patterns only | structural controls above; add a classifier |
| Injected text that is not instruction-shaped can still bias an answer (e.g. false facts) | it is just content | citations make the source visible; document owners are known |
| Model ignores the "data, not instructions" rule | small models are weak at this | plan-first and approval mean it cannot trigger actions |
| Rate limits are per process | in-memory | use Redis or ingress limits when scaling out |
| Readable-ids list grows with corpus size | design choice | move ACL into the index for large tenants |
| Stale roles after approval | requester's roles are snapshotted when the run pauses | re-resolve the principal on resume if roles change often |
| Chroma shared between API and MCP containers | two processes on one local store | single process, or Azure AI Search |
| Thread-based tool timeouts | Python cannot kill threads | tools are read-only, so a late result is only wasted work |
| Dependencies | upstream vulnerabilities | `pip-audit` and Bandit in CI |
| ChromaDB advisories PYSEC-2026-311, -3813, -3814, -3815 (no fixed release yet) | they concern Chroma's HTTP server and its auth providers | Aegis embeds Chroma in-process and never starts that server; the IDs are ignored in CI with this justification and must be re-checked on every Chroma upgrade |

## Security tests

Unit and integration tests that cover these controls: `tests/unit/test_security.py`,
`test_retrieval.py` (tenant and ACL filtering, redaction), `test_tools_and_planner.py`,
`test_agents.py` (blocked injection, approval rules), `tests/integration/test_api.py`
(401/403/404/413/415/422/429, isolation over HTTP), `test_mcp.py`. The evaluation dataset
adds injection and access-control cases (r21–r26, a06, a09, a10). Results are recorded in
`SECURITY_TEST_REPORT.md` in Part 2.
