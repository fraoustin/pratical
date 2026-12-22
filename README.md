# pratical

*[Version française](README.fr.md)*

Basic building blocks shared by Python projects:

- **logs**: four extra logging levels (`ANALYZE`, `METRIC`, `AUDIT`, `SECURITY`), the `@logging.metric`
  and `@logging.analyze` decorators (sync and async), `setup_logging()` and `mask()`;
- **DictAsClass**: a dict whose keys are also attributes, recursively;
- **decorators**: apply a decorator to a whole class, module or function in one call;
- **dbpool** (optional): a SQLAlchemy connection pool for any database (MariaDB/MySQL, PostgreSQL,
  SQL Server, Oracle, SQLite...);
- **mcp** (optional): the HTTP layer shared by MCP servers: `/version` and `/health` endpoints, CORS,
  Bearer token authentication, uvicorn log configuration.

Requires Python 3.12 or later.

## Installation

```bash
pip install pratical            # logs, DictAsClass, decorators
pip install "pratical[db]"      # + connection pool (SQLAlchemy)
pip install "pratical[mcp]"     # + HTTP layer for MCP servers (MCP SDK v2)
pip install "pratical[db,mcp]"  # everything
```

The connection pool also needs the driver of your database, e.g. `pymysql` (MariaDB/MySQL) or
`psycopg` (PostgreSQL).

## Logs

Importing `pratical` installs the extra levels: they are then available everywhere through the
`logging` module, as functions (`logging.audit(...)`) and as logger methods (`logger.audit(...)`).

| Level | Value | Usage |
|---|---|---|
| `logging.analyze()` | 15 | debug details: payloads, intermediate data; also a **decorator** |
| `logging.metric()` | 16 | counters and durations; also a **decorator** |
| `logging.info/warning/error/critical` | standard | life cycle, errors |
| `logging.audit()` | 60 | notable state change (file written, data modified...) |
| `logging.security()` | 80 | access, authentication, use of a secret |

```python
import logging

import pratical
from pratical import mask, setup_logging

setup_logging("METRIC", rich_output=True)   # Rich console; rich_output=False for plain text


@logging.metric          # logs the call (INFO), the duration (METRIC) and the error if any (ERROR)
def load(path: str) -> int:
    ...


@logging.analyze         # logs every argument and the result (ANALYZE)
async def fetch(url: str) -> dict:
    ...


logging.audit("File report.csv written")
logging.security(f"Using API key {mask(api_key)}")   # never log a secret in clear: '****x7Kq2'
```

- `setup_logging(level="METRIC", fmt=..., datefmt=..., rich_output=False)` puts a single handler on the
  root logger and removes the handlers of the other loggers (`clean_log()`), which then propagate to it.
  An unknown level falls back to `INFO`.
- `mask(secret)` keeps only the last 5 characters of a secret (or hides it completely if it is short).
- The source file and line shown in the logs are those of your code, even through the decorators.
- `@logging.analyze` writes the arguments and the result with `repr()`: do not use it on functions that
  receive secrets.

## DictAsClass

A dict whose keys are also read and written as attributes: `config.db.host` instead of
`config["db"]["host"]`. Handy for a configuration or a JSON response.

```python
from pratical import DictAsClass

config = DictAsClass.from_dict({"db": {"host": "localhost", "port": 3306}, "users": [{"name": "ada"}]})

config.db.host            # 'localhost'  (read, instead of config["db"]["host"])
config.users[0].name      # 'ada'        (dicts inside lists are converted too)
config.db.port = 3307     # write an existing key, like config["db"]["port"] = 3307
config.timeout = 30       # add a new key, like config["timeout"] = 30
config.to_dict()          # {'db': {'host': 'localhost', 'port': 3307}, 'users': [{'name': 'ada'}], 'timeout': 30}
```

Reading a missing attribute raises `AttributeError`. A key that has the name of a dict method (`items`,
`keys`, `copy`...) is only reachable with `config["items"]`.

## Decorators

```python
import logging

from pratical import add_decorator, decorate_all_methods


@decorate_all_methods(logging.metric)   # every method except __dunder__ ones
class Service:
    def run(self): ...


add_decorator("requests.api", logging.analyze)       # a module, by object or by name
add_decorator(Service, logging.metric)               # a class
add_decorator(my_function, logging.metric)           # a function, replaced in its module
add_decorator(instance.method, logging.metric)       # a method, replaced in its class
```

`decorate_module_functions(module_name, decorator, exclude=())` and
`decorate_module_classes(module_name, decorator, exclude=())` work on a module already imported.
Only the code that reaches the object through its module or class sees the decorated version: a name
already imported elsewhere with `from x import f` keeps the original function.

## Connection pool (`pratical[db]`)

A SQLAlchemy connection pool shared by the whole program, for any database: the database is chosen by
the URL only.

```python
from pratical import get_db, init_db

db = init_db("mysql+pymysql://user:password@host/base", pool_size=10, timeout=30)   # once, at startup
db.check()                # fails at once if the URL, the driver or the credentials are wrong
db.dialect                # 'MariaDB 10.11'

with get_db().connection() as conn:       # one transaction: committed at the end, rolled back on error
    conn.exec_driver_sql("UPDATE person SET active = 1")
with get_db().locked(f"person-{id}") as conn:   # same, one thread at a time per key (in this process)
    ...
```

- The pool is a singleton: `init_db()` creates it once, `get_db()` returns it anywhere,
  `close_db()` closes it.
- Connections are checked before use (`pool_pre_ping`) and renewed every hour; the pool never opens
  more than `pool_size` connections and waits up to `timeout` seconds for a free one.
- `get_db().engine` gives access to the full SQLAlchemy engine, for everything else.
- In-memory SQLite (`sqlite://`) uses a single connection shared by every thread, otherwise each
  connection would see its own empty database.

### Usage example: query functions

The library only provides the pool. Query functions depend on each project; here are the ones you can
write in your own code, with named parameters (`:name`, the same syntax for every database):

```python
import logging

from sqlalchemy import text

from pratical import get_db


def fetch_all(sql: str, params: dict | None = None) -> list[dict]:
    """Run a query with named parameters (':name') and return the rows as dicts."""
    logging.analyze(f"SQL: {sql} | params={params}")
    with get_db().connection() as conn:
        return [dict(row) for row in conn.execute(text(sql), params or {}).mappings()]


def fetch_one(sql: str, params: dict | None = None) -> dict | None:
    """Like fetch_all(), but return only the first row, or None."""
    rows = fetch_all(sql, params)
    return rows[0] if rows else None


def execute(sql: str, params: dict | list[dict] | None = None) -> int:
    """Run a write statement in its own transaction; return the number of rows affected.

    A list of dicts as `params` runs the statement once per dict.
    """
    logging.analyze(f"SQL: {sql} | params={params}")
    with get_db().connection() as conn:
        return conn.execute(text(sql), params or {}).rowcount


rows = fetch_all("SELECT id, name FROM person WHERE name = :name", {"name": "Ada"})   # list of dicts
row = fetch_one("SELECT * FROM person WHERE id = :id", {"id": 1})                      # dict or None
count = execute("UPDATE person SET name = :name WHERE id = :id", {"name": "Ada", "id": 1})
```

## HTTP layer for MCP servers (`pratical[mcp]`)

Everything the MCP servers built on the [MCP Python SDK](https://pypi.org/project/mcp/) v2 share:
the `/version` and `/health` endpoints, CORS, Bearer token authentication and the uvicorn log
configuration. A server's `main.py` becomes:

```python
import logging

import uvicorn
from mcp.server.mcpserver import MCPServer

from pratical.mcp import build_app, mask, setup_logging, uvicorn_log_config

mcp = MCPServer("MCP Server Example", version="1.0.0")
# mcp.add_tool(...)

setup_logging(LOG_LEVEL, LOG_FORMAT, DATE_FORMAT, rich_output=(ENV == "dev"))
if MCP_TOKEN:
    logging.security(f"Authentication by token {mask(MCP_TOKEN)}")
app = build_app(mcp, token=MCP_TOKEN, host=MCP_HOST, env=ENV, log_level=LOG_LEVEL)
uvicorn.run(app, host=MCP_HOST, port=MCP_PORT,
            log_config=uvicorn_log_config(LOG_LEVEL, LOG_FORMAT, DATE_FORMAT))
```

- `build_app(mcp, token="", *, host="127.0.0.1", public_paths=PUBLIC_PATHS, env="prod", log_level="INFO",
  stateless_http=True)` returns the Starlette app: the MCP endpoint on `/mcp`, plus
  - `GET /version`: `{"name", "version", "env", "log"}`, name and version taken from the `MCPServer`;
  - `GET /health`: `{"status": "ok"}`, for the Docker `HEALTHCHECK`;
  - CORS open to every origin, exposing the `mcp-session-id` header;
  - the token authentication, **only when `token` is not empty**.
- `TokenAuthMiddleware` can also be used alone:
  `app.add_middleware(TokenAuthMiddleware, token=TOKEN, public_paths=("/version", "/health"))`.
  Every request must carry `Authorization: Bearer <token>`, otherwise it gets a `401`. The paths in
  `public_paths` (default `PUBLIC_PATHS`: `/version`, `/health`, `/favicon.ico`) and the CORS preflight
  requests (`OPTIONS`) are let through. Every attempt is logged at `SECURITY` level with the MCP tool or
  method called; the JSON body of authenticated requests is logged at `ANALYZE` level; the tokens are
  never logged in clear.
- `uvicorn_log_config(level, fmt, datefmt)` is the `log_config` of `uvicorn.run()`: the `uvicorn` and `mcp`
  loggers propagate to the handler set by `setup_logging()`.
- `mask` and `setup_logging` are re-exported, so `from basic import ...` becomes `from pratical.mcp import ...`.

## Development

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt   # the library in editable mode, every extra, test and build tools
.venv/bin/python -m unittest                # run the tests
```

The tests use only `unittest`; the tests of `dbpool` and `mcp` are skipped when their extra is not
installed. `dbpool` is tested with SQLite, no database server is needed.

## License

MIT, see [LICENSE](LICENSE).
