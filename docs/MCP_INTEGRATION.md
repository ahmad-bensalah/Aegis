# MCP integration

Aegis can act as a [Model Context Protocol](https://modelcontextprotocol.io) server, so an
MCP-capable assistant can search and question the same document library, with the same
permissions as the REST API.

## Tools

| Tool | Arguments | Returns |
|---|---|---|
| `search_knowledge_base` | `query` (2–500 chars), `top_k` (1–10) | passages: chunk id, document, page, score, text |
| `ask_aegis` | `question` (2–2000 chars) | answer, `answered`, citations with quotes, mode, refusal reason |
| `retrieve_source` | `chunk_id` | one passage |
| `summarize_document` | `document_id`, `focus`? | cited summary |

Schemas come from the function signatures and are published through `tools/list`. Upload,
delete, approval and admin features are deliberately **not** exposed.

## Running

**Streamable HTTP** (network clients):

```bash
python -m app.mcp --transport streamable-http          # http://127.0.0.1:8001/mcp
```

Each request must carry `Authorization: Bearer <token>`: a local dev token
(`scripts/issue_dev_token.py`) or an Entra ID access token for the API. Requests without a
valid token get `401` with a `WWW-Authenticate` header pointing at
`/.well-known/oauth-protected-resource/mcp` (RFC 9728 metadata, served by the SDK).

**stdio** (local desktop clients):

```bash
export AEGIS_MCP_TOKEN=$(python scripts/issue_dev_token.py --user analyst --tenant corvane --role viewer)
python -m app.mcp --transport stdio
```

A pipe carries no headers, so the process verifies `AEGIS_MCP_TOKEN` once at start-up and
serves only that user. Logs go to stderr so they don't corrupt the protocol on stdout.

## Client configuration examples

Desktop clients that launch stdio servers usually take a JSON block like this
(paths are examples):

```json
{
  "mcpServers": {
    "aegis": {
      "command": "/path/to/Aegis/.venv/bin/python",
      "args": ["-m", "app.mcp", "--transport", "stdio"],
      "cwd": "/path/to/Aegis",
      "env": { "AEGIS_MCP_TOKEN": "<token>" }
    }
  }
}
```

For HTTP, point the client at `http://127.0.0.1:8001/mcp` and configure the bearer token.
With the Python SDK:

```python
import asyncio
from mcp import Client

async def main():
    async with Client("http://127.0.0.1:8001/mcp", headers={"Authorization": "Bearer <token>"}) as client:
        tools = await client.list_tools()
        result = await client.call_tool("ask_aegis", {"question": "What is the minimum password length?"})
        print(result.structured_content)

asyncio.run(main())
```

The exact keyword for passing headers depends on the SDK version; check the SDK's client
documentation if `headers=` is not accepted.

To inspect the server interactively: `npx @modelcontextprotocol/inspector` and connect to
the URL above.

## Security notes

- Same authenticator, same `Principal`, same retrieval filters as the API: an MCP client
  can never see more than its user could through REST.
- Tool errors return a short code and message (`not_found: Passage not found`), never internals.
- Retrieved text in tool results is the redacted version; the calling assistant still
  receives document text, so it should treat tool output as untrusted data too.
- The stdio mode trusts the local process boundary. Do not expose a stdio server through a
  network wrapper without adding authentication.
- In docker-compose the MCP server shares the API's Chroma volume; see the note in
  `docker-compose.yml`.

## Implementation

`app/mcp/server.py`, built on `mcp.server.MCPServer` (SDK 2.x). The 1.x `FastMCP` import
used by the GenAI_Agents tutorial was removed in 2.x. The `TokenVerifier` wraps Aegis'
authenticator; `get_access_token()` gives each tool call the verified token, from which the
principal is rebuilt.
