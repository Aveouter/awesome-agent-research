"""serve-mcp: expose the ARLE Literature tools over the official MCP stdio transport."""
from __future__ import annotations

NAME = "serve-mcp"


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        NAME,
        help="Serve ARLE Literature tools over the official MCP stdio transport.",
        description=(
            "Start the official Python MCP SDK stdio server. stdout carries only MCP "
            "JSON-RPC protocol messages and diagnostics go to stderr. The SQLite "
            "database is selected only by the global --db option or ARLE_DB; every "
            "tool call returns the T06 JSON envelope. Requires the optional [mcp] "
            "extra (python -m pip install -e \".[mcp]\")."
        ),
    )
    parser.set_defaults(handler=handle)


def handle(args):
    """Run the stdio server; stdout belongs to MCP, never to a CLI envelope.

    A completed server loop ends the process with status 0 rather than returning a
    CommandResult: cli.main would otherwise print a T06 envelope after the MCP
    protocol stream, breaking stdout purity.  Before any protocol traffic a
    missing SDK raises ArleError so cli.main still emits the ordinary T06 error
    envelope with code mcp_dependency_missing.
    """
    from ..api import mcp as mcp_api

    mcp_api.run_stdio(db_path=args.db)
    raise SystemExit(0)