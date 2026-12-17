"""serve-http: run the versioned loopback ARLE HTTP API."""
from __future__ import annotations

import sys

from ..api.http import DEFAULT_HOST, DEFAULT_PORT, create_server
from ..envelope import CommandResult, success

NAME = "serve-http"


def register(subparsers) -> None:
    parser = subparsers.add_parser(
        NAME,
        help="Serve the versioned local ARLE HTTP API on loopback (127.0.0.1 by default).",
        description=(
            "Serve POST /search-papers, /search-passages, /verify-claim, /research, "
            "GET /runs/{id} and GET /openapi.json. The server is synchronous, uses "
            "the deterministic offline fake providers, and never accepts file paths "
            "or provider names. It binds 127.0.0.1 unless --allow-non-loopback is set."
        ),
    )
    parser.add_argument(
        "--host",
        default=DEFAULT_HOST,
        help="Bind address (default 127.0.0.1; non-loopback needs --allow-non-loopback).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help="TCP port (default 8765; use 0 for an ephemeral loopback port).",
    )
    parser.add_argument(
        "--allow-non-loopback",
        action="store_true",
        help=(
            "Explicitly allow a non-loopback bind. The API has no authentication or TLS; "
            "expose it only on a trusted network."
        ),
    )
    parser.set_defaults(handler=handle)


def handle(args) -> CommandResult:
    server = create_server(
        args.db,
        host=args.host,
        port=args.port,
        allow_non_loopback=bool(args.allow_non_loopback),
    )
    host, port = server.server_address[:2]
    print(
        "ARLE HTTP API listening on http://%s:%s (loopback unless explicitly opted out)"
        % (host, port),
        file=sys.stderr,
        flush=True,
    )
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return success({"host": host, "port": port})
