"""
HTTP layer shared by the MCP servers: public endpoints (/version, /health), Bearer token authentication,
CORS, assembly of the Starlette app around an MCPServer, and the uvicorn log configuration.

Optional module: install it with `pip install pratical[mcp]` (MCP Python SDK v2, which brings
Starlette and uvicorn). Typical use in a server's main.py:

    from pratical.mcp import build_app, mask, setup_logging, uvicorn_log_config

    setup_logging(LOG_LEVEL, LOG_FORMAT, DATE_FORMAT, rich_output=(ENV == 'dev'))
    app = build_app(mcp, token=MCP_TOKEN, host=MCP_HOST, env=ENV, log_level=LOG_LEVEL,
                    cors_origins=os.getenv("MCP_CORS_ORIGINS", "*"))
    uvicorn.run(app, host=MCP_HOST, port=MCP_PORT, log_config=uvicorn_log_config(LOG_LEVEL, LOG_FORMAT, DATE_FORMAT))
"""
import hmac
import logging
from typing import Any, Iterable

try:
    from mcp.server.mcpserver import MCPServer
    from starlette.applications import Starlette
    from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
    from starlette.middleware.cors import CORSMiddleware
    from starlette.requests import Request
    from starlette.responses import JSONResponse, Response
    from starlette.routing import Route
    from starlette.types import ASGIApp
except ImportError as err:   # pragma: no cover - depends on the installed extras
    raise ImportError("pratical.mcp needs the MCP Python SDK v2: pip install 'pratical[mcp]'") from err

from .logs import mask, setup_logging  # noqa: F401  (re-exported: everything main.py needs comes from here)

__all__ = [
    "PUBLIC_PATHS",
    "TokenAuthMiddleware", "build_app", "health_endpoint", "make_version_endpoint", "parse_origins",
    "uvicorn_log_config",
    "mask", "setup_logging",
]

# Paths reachable without the token: monitoring and the browser's favicon request.
PUBLIC_PATHS = ("/version", "/health", "/favicon.ico")


################ HTTP endpoints #######################################

def make_version_endpoint(name: str, version: str, env: str, log_level: str):
    """Build the /version endpoint: name, version, environment and log level of the server."""
    payload = {"name": name, "version": version, "env": env, "log": log_level}

    async def version_endpoint(request: Request) -> JSONResponse:
        return JSONResponse(payload)

    return version_endpoint


async def health_endpoint(request: Request) -> JSONResponse:
    """The /health endpoint, for the Docker HEALTHCHECK and the monitoring."""
    return JSONResponse({"status": "ok"})


################ CORS #################################################

def parse_origins(value: str | Iterable[str] | None) -> tuple[str, ...]:
    """Normalize the origins allowed by CORS, e.g. read from an environment variable.

    - `None`, `""` or an empty list: `()`, CORS disabled;
    - `"*"` (alone or among other origins): `("*",)`, every origin;
    - `"https://a.org, https://b.org"` or a list: the origins, without blanks nor trailing `/`.
    """
    if value is None:
        return ()
    items = value.split(",") if isinstance(value, str) else value
    origins = tuple(dict.fromkeys(o.strip().rstrip("/") for o in items if o and o.strip()))
    return ("*",) if "*" in origins else origins


def is_preflight(request: Request) -> bool:
    """True for a CORS preflight request: OPTIONS with an `Access-Control-Request-Method` header."""
    return request.method == "OPTIONS" and "access-control-request-method" in request.headers


################ authentication #######################################

class TokenAuthMiddleware(BaseHTTPMiddleware):
    """Reject (401) every request without `Authorization: Bearer <token>`.

    The paths in `public_paths` are let through, and so are the CORS preflight requests (OPTIONS with an
    `Access-Control-Request-Method` header) when `allow_preflight` is True: a browser never sends the
    token in a preflight. Any other OPTIONS request needs the token.
    Every attempt is logged at SECURITY level, with the MCP tool or method called for JSON requests;
    the tokens are never logged in clear. The JSON body is logged at ANALYZE level.

    Usage: `app.add_middleware(TokenAuthMiddleware, token=MCP_TOKEN, public_paths=PUBLIC_PATHS)`.
    """

    def __init__(self, app: ASGIApp, token: str, public_paths: Iterable[str] = PUBLIC_PATHS,
                 allow_preflight: bool = True) -> None:
        if not token:
            raise ValueError("The authentication token must not be empty")
        super().__init__(app)
        self._expected = f"Bearer {token}".encode()
        self.public_paths = frozenset(public_paths)
        self.allow_preflight = allow_preflight

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if request.url.path in self.public_paths or (self.allow_preflight and is_preflight(request)):
            return await call_next(request)

        call = f"{request.method} {request.url.path}"
        auth = request.headers.get("Authorization", "")
        if not hmac.compare_digest(auth.encode(), self._expected):
            logging.security(f"Authentication failed {call} ({mask(auth)})")
            return JSONResponse(
                {"error": "Unauthorized"},
                status_code=401,
                headers={"WWW-Authenticate": "Bearer"},
            )

        # the body is read only once authenticated: an anonymous client cannot make the server parse it
        if request.headers.get("content-type", "").startswith("application/json"):
            try:
                body = await request.json()
                logging.analyze(body)
                if isinstance(body, dict):
                    call = body.get("method", "unknown")
                    if isinstance(body.get("params"), dict) and "name" in body["params"]:
                        call = body["params"]["name"]
            except Exception:
                pass

        logging.security(f"Authentication succeeded {call}")
        return await call_next(request)


################ app ##################################################

def build_app(mcp: MCPServer,
              token: str = "",
              *,
              host: str = "127.0.0.1",
              public_paths: Iterable[str] = PUBLIC_PATHS,
              env: str = "prod",
              log_level: str = "INFO",
              stateless_http: bool = True,
              cors_origins: str | Iterable[str] | None = ("*",)) -> Starlette:
    """Streamable HTTP app of the MCP server (on /mcp), plus /version, /health, CORS and token authentication.

    - `token`: the authentication is enabled only when it is not empty;
    - `host`: the host the server listens on, given to the MCP SDK (DNS rebinding protection);
    - `env`, `log_level`: shown by /version, with the name and version of `mcp`;
    - `cors_origins`: origins allowed to call the server from a browser, as accepted by `parse_origins()`:
      `"*"` (default) for every origin, a list or a comma-separated string of origins, `None` or `""` to
      disable CORS (a server only called by other servers does not need it).
    """
    origins = parse_origins(cors_origins)
    app = mcp.streamable_http_app(stateless_http=stateless_http, host=host)

    app.routes.append(Route("/version", make_version_endpoint(mcp.name, mcp.version, env, log_level), methods=["GET"]))
    app.routes.append(Route("/health", health_endpoint, methods=["GET"]))

    if origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(origins),
            allow_methods=["*"],
            allow_headers=["*"],
            expose_headers=["mcp-session-id"],
            allow_credentials=False,
        )
        logging.security(f"CORS allowed origins: {', '.join(origins)}")
    else:
        logging.security("CORS disabled")
    # added last, so it is the outermost middleware: the token is checked before anything else;
    # the preflight requests are let through only when CORS answers them
    if token:
        app.add_middleware(TokenAuthMiddleware, token=token, public_paths=public_paths,
                           allow_preflight=bool(origins))
    return app


################ uvicorn logs #########################################

def uvicorn_log_config(level: str, fmt: str, datefmt: str) -> dict[str, Any]:
    """log_config for uvicorn.run(): the uvicorn and mcp loggers propagate to the root handler set by setup_logging()."""
    return {
        "version": 1,
        "disable_existing_loggers": False,
        "formatters": {
            "default": {"format": fmt, "datefmt": datefmt},
        },
        "loggers": {
            "uvicorn": {"handlers": [], "level": level, "propagate": True},
            "mcp": {"handlers": [], "level": level, "propagate": True},
        },
    }
