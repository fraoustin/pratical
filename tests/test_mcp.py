"""
Tests unitaires pour pratical/mcp.py (extra `pratical[mcp]`).

Utilise le TestClient de Starlette (necessite httpx) et un vrai MCPServer du SDK MCP v2.
Les tests sont ignores si le SDK MCP ou httpx ne sont pas installes.
"""
import importlib.util
import logging
import logging.config
import unittest

HAS_DEPS = all(importlib.util.find_spec(m) is not None for m in ("mcp", "starlette", "httpx"))

if HAS_DEPS:
    from mcp.server.mcpserver import MCPServer
    from starlette.applications import Starlette
    from starlette.requests import Request
    from starlette.responses import JSONResponse
    from starlette.routing import Route
    from starlette.testclient import TestClient

    from pratical import logs
    from pratical.mcp import (
        PUBLIC_PATHS, TokenAuthMiddleware, build_app, health_endpoint, make_version_endpoint, mask,
        parse_origins, setup_logging, uvicorn_log_config,
    )

SKIP_REASON = "Le SDK MCP v2 ou httpx ne sont pas installes (pip install pratical[test])"
TOKEN = "s3cr3t-token-for-tests"
AUTH = {"Authorization": f"Bearer {TOKEN}"}
MCP_HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}
PREFLIGHT = {"Origin": "https://example.org", "Access-Control-Request-Method": "POST"}


@unittest.skipUnless(HAS_DEPS, SKIP_REASON)
class TestTokenAuthMiddleware(unittest.TestCase):
    """Le middleware seul, sur une petite application Starlette."""

    def setUp(self):
        async def echo(request: Request):
            body = await request.body()   # le corps doit rester lisible apres le middleware
            return JSONResponse({"ok": True, "body": body.decode()})

        async def public(request: Request):
            return JSONResponse({"public": True})

        app = Starlette(routes=[
            Route("/mcp", echo, methods=["GET", "POST", "OPTIONS"]),
            Route("/version", public),
            Route("/other", public),
        ])
        app.add_middleware(TokenAuthMiddleware, token=TOKEN)
        self.client = TestClient(app)

    def test_valid_token_is_accepted(self):
        self.assertEqual(self.client.get("/mcp", headers=AUTH).status_code, 200)

    def test_missing_token_is_rejected(self):
        response = self.client.get("/mcp")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json(), {"error": "Unauthorized"})
        self.assertEqual(response.headers["WWW-Authenticate"], "Bearer")

    def test_wrong_token_is_rejected(self):
        self.assertEqual(self.client.get("/mcp", headers={"Authorization": "Bearer wrong"}).status_code, 401)

    def test_token_without_bearer_prefix_is_rejected(self):
        self.assertEqual(self.client.get("/mcp", headers={"Authorization": TOKEN}).status_code, 401)

    def test_default_public_paths_need_no_token(self):
        self.assertEqual(self.client.get("/version").status_code, 200)
        self.assertEqual(self.client.get("/other").status_code, 401)

    def test_options_preflight_needs_no_token(self):
        self.assertEqual(self.client.options("/mcp", headers=PREFLIGHT).status_code, 200)

    def test_options_without_preflight_header_needs_token(self):
        self.assertEqual(self.client.options("/mcp").status_code, 401)
        self.assertEqual(self.client.options("/mcp", headers={"Origin": "https://example.org"}).status_code, 401)
        self.assertEqual(self.client.options("/mcp", headers=AUTH).status_code, 200)

    def test_preflight_needs_token_when_not_allowed(self):
        app = Starlette(routes=[Route("/mcp", lambda request: JSONResponse({}), methods=["OPTIONS"])])
        app.add_middleware(TokenAuthMiddleware, token=TOKEN, allow_preflight=False)
        client = TestClient(app)
        self.assertEqual(client.options("/mcp", headers=PREFLIGHT).status_code, 401)
        self.assertEqual(client.options("/mcp", headers={**PREFLIGHT, **AUTH}).status_code, 200)

    def test_body_is_still_readable_by_the_endpoint(self):
        payload = '{"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "get_weather"}}'
        response = self.client.post("/mcp", content=payload,
                                    headers={**AUTH, "Content-Type": "application/json"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["body"], payload)

    def test_success_is_logged_with_tool_name(self):
        payload = {"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "get_weather"}}
        with self.assertLogs(level="SECURITY") as captured:
            self.client.post("/mcp", json=payload, headers=AUTH)
        self.assertIn("Authentication succeeded get_weather", captured.output[0])

    def test_success_is_logged_with_method_name(self):
        with self.assertLogs(level="SECURITY") as captured:
            self.client.post("/mcp", json={"jsonrpc": "2.0", "method": "tools/list"}, headers=AUTH)
        self.assertIn("Authentication succeeded tools/list", captured.output[0])

    def test_success_without_json_is_logged_with_http_call(self):
        with self.assertLogs(level="SECURITY") as captured:
            self.client.get("/mcp", headers=AUTH)
        self.assertIn("Authentication succeeded GET /mcp", captured.output[0])

    def test_json_body_is_logged_at_analyze_level(self):
        with self.assertLogs(level="ANALYZE") as captured:
            self.client.post("/mcp", json={"method": "tools/list"}, headers=AUTH)
        self.assertTrue(any("tools/list" in line and line.startswith("ANALYZE") for line in captured.output))

    def test_body_of_rejected_request_is_not_read(self):
        with self.assertLogs(level="ANALYZE") as captured:
            self.client.post("/mcp", json={"method": "tools/list"})
        self.assertFalse(any(line.startswith("ANALYZE") for line in captured.output))
        self.assertIn("Authentication failed POST /mcp", captured.output[0])

    def test_invalid_json_body_does_not_break_the_request(self):
        response = self.client.post("/mcp", content="{not json",
                                    headers={**AUTH, "Content-Type": "application/json"})
        self.assertEqual(response.status_code, 200)

    def test_received_token_is_never_logged_in_clear(self):
        wrong = "Bearer a-very-long-wrong-token-12345"
        with self.assertLogs(level="SECURITY") as captured:
            self.client.get("/mcp", headers={"Authorization": wrong})
            self.client.get("/mcp", headers=AUTH)
        output = "\n".join(captured.output)
        self.assertNotIn(wrong, output)
        self.assertNotIn(TOKEN, output)
        self.assertIn(mask(wrong), output)

    def test_empty_token_is_refused(self):
        with self.assertRaises(ValueError):
            TokenAuthMiddleware(Starlette(), token="")

    def test_custom_public_paths(self):
        app = Starlette(routes=[Route("/other", lambda request: JSONResponse({}))])
        app.add_middleware(TokenAuthMiddleware, token=TOKEN, public_paths=("/other",))
        self.assertEqual(TestClient(app).get("/other").status_code, 200)


@unittest.skipUnless(HAS_DEPS, SKIP_REASON)
class TestBuildApp(unittest.TestCase):
    """L'application complete, autour d'un vrai MCPServer."""

    def setUp(self):
        # MCPServer() ajoute son propre handler au logger racine : on restaure l'etat ensuite
        root = logging.getLogger()
        handlers, level = list(root.handlers), root.level
        self.addCleanup(lambda: (root.handlers.__setitem__(slice(None), handlers), root.setLevel(level)))

    def make_server(self):
        server = MCPServer("Test Server", version="1.2.3")

        def add(a: int, b: int) -> int:
            """Add two numbers."""
            return a + b

        server.add_tool(add, name="add")
        return server

    def client(self, **kwargs):
        app = build_app(self.make_server(), host="testserver", **kwargs)
        return TestClient(app)

    def test_version_endpoint(self):
        with self.client(token=TOKEN, env="dev", log_level="METRIC") as client:
            response = client.get("/version")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(),
                         {"name": "Test Server", "version": "1.2.3", "env": "dev", "log": "METRIC"})

    def test_health_endpoint(self):
        with self.client(token=TOKEN) as client:
            response = client.get("/health")
        self.assertEqual(response.json(), {"status": "ok"})

    def test_mcp_endpoint_requires_token(self):
        with self.client(token=TOKEN) as client:
            response = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                                   headers=MCP_HEADERS)
        self.assertEqual(response.status_code, 401)

    def test_mcp_tools_list_with_token(self):
        with self.client(token=TOKEN) as client:
            response = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                                   headers={**MCP_HEADERS, **AUTH})
        self.assertEqual(response.status_code, 200)
        self.assertIn('"add"', response.text)

    def test_no_token_disables_authentication(self):
        with self.client() as client:
            response = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                                   headers=MCP_HEADERS)
        self.assertEqual(response.status_code, 200)

    def test_cors_preflight(self):
        with self.client(token=TOKEN) as client:
            response = client.options("/mcp", headers=PREFLIGHT)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["access-control-allow-origin"], "*")
        self.assertIn("mcp-session-id", self.client(token=TOKEN).get(
            "/health", headers={"Origin": "https://example.org"}).headers["access-control-expose-headers"])

    def test_cors_default_allows_every_origin(self):
        with self.client() as client:
            response = client.get("/health", headers={"Origin": "https://any.example.com"})
        self.assertEqual(response.headers["access-control-allow-origin"], "*")

    def test_cors_restricted_to_given_origins(self):
        with self.client(token=TOKEN, cors_origins=["https://example.org"]) as client:
            allowed = client.options("/mcp", headers=PREFLIGHT)
            refused = client.options("/mcp", headers={**PREFLIGHT, "Origin": "https://evil.example.com"})
            simple = client.get("/health", headers={"Origin": "https://evil.example.com"})
        self.assertEqual(allowed.status_code, 200)
        self.assertEqual(allowed.headers["access-control-allow-origin"], "https://example.org")
        self.assertEqual(refused.status_code, 400)
        self.assertNotIn("access-control-allow-origin", refused.headers)
        self.assertNotIn("access-control-allow-origin", simple.headers)

    def test_cors_origins_as_string(self):
        with self.client(cors_origins="https://a.example.com, https://b.example.com/") as client:
            response = client.get("/health", headers={"Origin": "https://b.example.com"})
        self.assertEqual(response.headers["access-control-allow-origin"], "https://b.example.com")

    def test_cors_disabled(self):
        for value in (None, "", []):
            with self.subTest(cors_origins=value), self.client(token=TOKEN, cors_origins=value) as client:
                simple = client.get("/health", headers={"Origin": "https://example.org"})
                preflight = client.options("/mcp", headers=PREFLIGHT)
                self.assertNotIn("access-control-allow-origin", simple.headers)
                # no CORS: the preflight is an ordinary request and needs the token
                self.assertEqual(preflight.status_code, 401)

    def test_cors_disabled_without_token(self):
        with self.client(cors_origins=None) as client:
            response = client.get("/health", headers={"Origin": "https://example.org"})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("access-control-allow-origin", response.headers)

    def test_cors_configuration_is_logged(self):
        with self.assertLogs(level="SECURITY") as captured:
            build_app(self.make_server(), host="testserver", cors_origins="https://a.example.com, https://b.example.com")
        self.assertIn("CORS allowed origins: https://a.example.com, https://b.example.com", captured.output[0])
        with self.assertLogs(level="SECURITY") as captured:
            build_app(self.make_server(), host="testserver", cors_origins=None)
        self.assertIn("CORS disabled", captured.output[0])


@unittest.skipUnless(HAS_DEPS, SKIP_REASON)
class TestParseOrigins(unittest.TestCase):
    def test_empty_values_disable_cors(self):
        for value in (None, "", " ", ",", " , ", [], ()):
            with self.subTest(value=value):
                self.assertEqual(parse_origins(value), ())

    def test_star(self):
        self.assertEqual(parse_origins("*"), ("*",))
        self.assertEqual(parse_origins(" * "), ("*",))
        self.assertEqual(parse_origins(["*"]), ("*",))

    def test_star_among_origins_allows_every_origin(self):
        self.assertEqual(parse_origins("https://a.example.com, *"), ("*",))

    def test_comma_separated_string(self):
        self.assertEqual(parse_origins(" https://a.example.com ,https://b.example.com:8443/ "),
                         ("https://a.example.com", "https://b.example.com:8443"))

    def test_iterable(self):
        self.assertEqual(parse_origins(["https://a.example.com/", " http://localhost:3000", ""]),
                         ("https://a.example.com", "http://localhost:3000"))

    def test_duplicates_are_removed_in_order(self):
        self.assertEqual(parse_origins("https://b.example.com, https://a.example.com, https://b.example.com/"),
                         ("https://b.example.com", "https://a.example.com"))


@unittest.skipUnless(HAS_DEPS, SKIP_REASON)
class TestEndpoints(unittest.TestCase):
    def test_make_version_endpoint(self):
        app = Starlette(routes=[Route("/version", make_version_endpoint("n", "1.0", "prod", "INFO"))])
        self.assertEqual(TestClient(app).get("/version").json(),
                         {"name": "n", "version": "1.0", "env": "prod", "log": "INFO"})

    def test_health_endpoint(self):
        app = Starlette(routes=[Route("/health", health_endpoint)])
        self.assertEqual(TestClient(app).get("/health").json(), {"status": "ok"})

    def test_public_paths(self):
        self.assertEqual(PUBLIC_PATHS, ("/version", "/health", "/favicon.ico"))


@unittest.skipUnless(HAS_DEPS, SKIP_REASON)
class TestUvicornLogConfig(unittest.TestCase):
    def test_loggers_propagate_to_root(self):
        config = uvicorn_log_config("METRIC", "%(message)s", "%H:%M")
        self.assertEqual(config["version"], 1)
        self.assertFalse(config["disable_existing_loggers"])
        self.assertEqual(config["formatters"]["default"], {"format": "%(message)s", "datefmt": "%H:%M"})
        for name in ("uvicorn", "mcp"):
            self.assertEqual(config["loggers"][name], {"handlers": [], "level": "METRIC", "propagate": True})

    def test_accepted_by_logging_dictconfig(self):
        root = logging.getLogger()
        previous = list(root.handlers), root.level
        self.addCleanup(lambda: (root.handlers.__setitem__(slice(None), previous[0]), root.setLevel(previous[1])))
        for name in ("uvicorn", "mcp"):
            self.addCleanup(logging.getLogger(name).setLevel, logging.getLogger(name).level)
        logging.config.dictConfig(uvicorn_log_config("METRIC", "%(message)s", "%H:%M"))
        self.assertEqual(logging.getLogger("uvicorn").level, logs.METRIC)

    def test_logging_helpers_are_re_exported(self):
        self.assertIs(mask, logs.mask)
        self.assertIs(setup_logging, logs.setup_logging)


if __name__ == "__main__":
    unittest.main()
