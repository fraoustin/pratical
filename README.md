# pratical

*[Version française](README.fr.md)*

Basic building blocks shared by Python projects:

- **logs**: four extra logging levels (`ANALYZE`, `METRIC`, `AUDIT`, `SECURITY`), the `@logging.metric`
  and `@logging.analyze` decorators (sync and async), `setup_logging()` and `mask()`;
- **config**: a `ConfigParser` whose sections inherit from each other through a `from` option, and
  `cast_value()` to turn a value into a bool, int or float;
- **singletons**: a `Singleton` base class and a `@singleton` decorator: a single instance per class;
- **DictAsClass**: a dict whose keys are also attributes, recursively;
- **decorators**: apply a decorator to a whole class, module or function in one call;
- **dbpool** (optional): a SQLAlchemy connection pool for any database (MariaDB/MySQL, PostgreSQL,
  SQL Server, Oracle, SQLite...);
- **mcp** (optional): the HTTP layer shared by MCP servers: `/version` and `/health` endpoints, CORS,
  Bearer token authentication, uvicorn log configuration.

Requires Python 3.12 or later.

## Installation

```bash
pip install pratical            # logs, ConfigParser, Singleton, DictAsClass, decorators
pip install "pratical[db]"      # + connection pool (SQLAlchemy)
pip install "pratical[mcp]"     # + HTTP layer for MCP servers (MCP SDK v2)
pip install "pratical[db,mcp]"  # everything
```

The connection pool also needs the driver of your database, e.g. `pymysql` (MariaDB/MySQL) or
`psycopg` (PostgreSQL).

## Logs

Four extra logging levels, available everywhere through `logging` as soon as `pratical` is imported.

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
logger = logging.getLogger(__name__)
logger.security(f"Using API key {mask(api_key)}")   # '****x7Kq2': never a secret in clear
```

- `setup_logging(level="METRIC", fmt=..., datefmt=..., rich_output=False)`: one output for every logger
  of the program.
- `mask(secret)`: hides a secret, keeping only its last characters.
- The file and line shown in the logs are those of your code, even through the decorators.
- Do not put `@logging.analyze` on a function that receives secrets: it logs its arguments.

## Configuration with inheritance

The standard `ConfigParser`, where a section can **inherit** the options of another one with `from`.

```ini
[DEFAULT]
vara = default vara

[modeone]
varb = varb
varc = varc from mode one

[modetwo]
from = modeone
varb = varb from modetwo
vard = vard
```

```python
from pratical import ConfigParser

config = ConfigParser()
config.read("config.ini", encoding="utf-8")

config["modetwo"]["varc"]          # 'varc from mode one'  (inherited from modeone)
config["modetwo"]["varb"]          # 'varb from modetwo'   (redefined in modetwo)
config["modetwo"]["vara"]          # 'default vara'        (DEFAULT section)
config.get("modetwo", "varc")      # same with get(); getint(), getboolean()... also work
dict(config["modetwo"])            # every option, the inherited ones included
config.ancestors("modetwo")        # ['modeone']: the parent sections, closest first

config.set("modetwo", "vard", "new value")
config.write()                     # written back to config.ini
```

- Inheritance on several levels: a section can inherit from a section that inherits itself.
- The closest value wins: the section, then its parents, then `DEFAULT`.
- Interpolation follows the section that is read: with `url = http://%(host)s:%(port)s` in the parent,
  a child that redefines `port` gets its own URL.
- A missing parent section or a loop (`a` from `b`, `b` from `a`) raises `InheritanceError`.
- `ConfigParser(inherited="extends")` uses another option name than `from`.
- `write()` without argument writes back to the file read; `write(fp)` writes to any file object.

`cast_value()` turns a configuration value into its Python type:

```python
from pratical import ConfigParser, cast_value

cast_value("true")                   # True
cast_value("8080")                   # 8080
cast_value("3.14")                   # 3.14
cast_value("localhost")              # 'localhost'  (unchanged)

config = ConfigParser(converters={"value": cast_value})    # adds getvalue()
config.read_string("[base]\nport = 8080\ndebug = true\n[dev]\nfrom = base\n")
config.getvalue("dev", "port")       # 8080
config["dev"].getvalue("debug")      # True
```

## Singletons

A class with a single instance: the first call creates it, the next ones return it. Inherit from
`Singleton` or decorate the class with `@singleton`, as you prefer.

```python
from pratical import Singleton, singleton


class Settings(Singleton):          # 1. inherit from Singleton
    def __init__(self, path: str = "config.ini") -> None:
        self.path = path


@singleton                          # 2. or decorate the class
class Cache:
    def __init__(self) -> None:
        self.data = {}


a = Settings("prod.ini")
b = Settings("other.ini")           # arguments of the next calls are ignored
a is b                              # True
b.path                              # 'prod.ini'
Cache() is Cache()                  # True

Settings.get_instance()             # the instance, or None if not created yet
Settings.reset_instance()           # forget it: the next Settings(...) creates a new one
```

- Thread-safe.
- Each class has its own instance, subclasses included.
- A class decorated with `@singleton` stays a normal class: `isinstance()`, subclassing, class methods,
  `abc.ABC`... keep working.

## DictAsClass

A dict whose keys are also attributes: `config.db.host` instead of `config["db"]["host"]`. Handy for a
configuration or a JSON response.

```python
from pratical import DictAsClass

config = DictAsClass.from_dict({"db": {"host": "localhost", "port": 3306}, "users": [{"name": "ada"}]})

config.db.host            # 'localhost'  (read, instead of config["db"]["host"])
config.users[0].name      # 'ada'        (dicts inside lists are converted too)
config.db.port = 3307     # write an existing key, like config["db"]["port"] = 3307
config.timeout = 30       # add a new key, like config["timeout"] = 30
config.to_dict()          # {'db': {'host': 'localhost', 'port': 3307}, 'users': [{'name': 'ada'}], 'timeout': 30}
config["items"]           # a key named like a dict method is only reachable this way
```

## Decorators

Apply a decorator to a whole class, module or function in one call.

```python
import logging

from pratical import add_decorator, decorate_all_methods, decorate_module_classes, decorate_module_functions


@decorate_all_methods(logging.metric)   # every method except __dunder__ ones
class Service:
    def run(self): ...


add_decorator("requests.api", logging.analyze)       # a module, by object or by name
add_decorator(Service, logging.metric)               # a class
add_decorator(my_function, logging.metric)           # a function
add_decorator(instance.method, logging.metric)       # a method, for every instance

decorate_module_functions("my_module", logging.metric, exclude=("main",))   # the functions of a module
decorate_module_classes("my_module", logging.metric)                         # the methods of its classes
```

Only the code that calls the object through its module or class sees the decorated version: a name already
imported with `from x import f` keeps the original.

## Connection pool (`pratical[db]`)

A connection pool shared by the whole program, for any database: just change the URL.

```python
from pratical import close_db, get_db, init_db

db = init_db("mysql+pymysql://user:password@host/base", pool_size=10, timeout=30)   # once, at startup
# or, with extra arguments for the driver:
# init_db("mysql+pymysql://user:password@host/base", charset="utf8mb4", ssl={"ca": "/etc/ssl/ca.pem"})
# or for SQLAlchemy's create_engine():
# init_db("mssql+pyodbc://user:password@dsn", engine_args={"fast_executemany": True})
# init_db("postgresql+psycopg2://user:password@host/base", engine_args={"executemany_mode": "values_plus_batch"})
db.check()                # fails at once if the URL, the driver or the credentials are wrong
db.dialect                # 'MariaDB 10.11'

with get_db().connection() as conn:       # one transaction: committed at the end, rolled back on error
    conn.exec_driver_sql("UPDATE person SET active = 1")
with get_db().locked(f"person-{id}") as conn:   # same, one thread at a time per key
    ...

get_db().engine           # the SQLAlchemy engine, for everything else
close_db()                # at the end of the program
```

- `init_db()` once, then `get_db()` anywhere in the program.
- At most `pool_size` connections, waiting up to `timeout` seconds for a free one.
- Every other argument of `init_db()` is passed to the database driver when a connection is opened
  (SSL, charset, connection timeout...).
- `engine_args` is passed to SQLAlchemy's `create_engine()` (`fast_executemany`, `executemany_mode`,
  `echo`, `isolation_level`...).
- Lost connections are replaced automatically.

### Usage example: query functions

Query functions to write in your own project, with named parameters (`:name`, the same for every database):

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

Everything the MCP servers built on the [MCP Python SDK](https://pypi.org/project/mcp/) v2 share. A
server's `main.py` becomes:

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

`build_app()` returns the application, with:

- the MCP endpoint on `/mcp`;
- `GET /version`: `{"name", "version", "env", "log"}`;
- `GET /health`: `{"status": "ok"}`, for the Docker `HEALTHCHECK`;
- CORS open to every origin;
- when `token` is given, Bearer token authentication: a request without `Authorization: Bearer <token>`
  gets a `401`, except on `/version`, `/health` and `/favicon.ico`. Every attempt is logged, without the
  token in clear.

The authentication can also be added to any Starlette application:

```python
from pratical.mcp import TokenAuthMiddleware

app.add_middleware(TokenAuthMiddleware, token=TOKEN, public_paths=("/version", "/health"))
```

`uvicorn_log_config()` sends the uvicorn logs to the output set by `setup_logging()`.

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
