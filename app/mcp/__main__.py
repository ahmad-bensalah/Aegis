"""Start the Aegis MCP server.

    python -m app.mcp --transport streamable-http        # http://127.0.0.1:8001/mcp
    AEGIS_MCP_TOKEN=<jwt> python -m app.mcp --transport stdio
"""

from __future__ import annotations

import argparse
import os
import sys

from app.core.config import get_settings
from app.core.container import build_container
from app.core.exceptions import AuthenticationError
from app.core.logging import configure_logging
from app.mcp.server import build_mcp_server


def main() -> None:
    parser = argparse.ArgumentParser(description="Aegis MCP server")
    parser.add_argument("--transport", choices=["stdio", "streamable-http"], default="streamable-http")
    parser.add_argument("--host", default=None)
    parser.add_argument("--port", type=int, default=None)
    args = parser.parse_args()

    settings = get_settings()
    # stdout belongs to the protocol on stdio: send logs to stderr there.
    configure_logging(
        settings.observability.log_level,
        settings.observability.log_json,
        stream=sys.stderr if args.transport == "stdio" else None,
    )

    container = build_container(settings)
    if args.transport == "stdio":
        token = os.environ.get("AEGIS_MCP_TOKEN")
        if not token:
            sys.exit("AEGIS_MCP_TOKEN is required for the stdio transport")
        try:
            principal = container.authenticator.verify(token)
        except AuthenticationError as exc:
            sys.exit(f"AEGIS_MCP_TOKEN rejected: {exc.message}")
        build_mcp_server(container, stdio_principal=principal, http=False).run("stdio")
        return

    server = build_mcp_server(container, http=True)
    server.run(
        "streamable-http",
        host=args.host or settings.mcp.host,
        port=args.port or settings.mcp.port,
    )


if __name__ == "__main__":
    main()
