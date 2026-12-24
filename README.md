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
- **dbpool**: a connection pool shared by the whole program, for SQLite, PostgreSQL, MariaDB/MySQL..., created from the driver arguments or from a URL;
- **mcp** (optional): the HTTP layer shared by MCP servers: `/version` and `/health` endpoints,
  token authentication, CORS, uvicorn logs.

Requires Python 3.12 or later.

## Installation

```bash
pip install pratical            # logs, ConfigParser, Singleton, DictAsClass, decorators, connection pool
pip install "pratical[mcp]"     # + HTTP layer for MCP servers
```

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

Each class has its own instance, subclasses included.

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

Call the decorated function through its module (`my_module.f()`): a name imported earlier with
`from my_module import f` keeps the original version.

## Connection pool

A connection pool shared by the whole program: create it once at startup, then use it anywhere.
SQLite works out of the box; for PostgreSQL or MariaDB/MySQL, install `psycopg` or `pymysql`.

```python
from pratical import close_db, get_db, init_db

db = init_db("data/app.db")             # SQLite, once, at startup

with get_db().connection() as conn:     # one transaction: committed at the end, cancelled on error
    conn.cursor().execute("UPDATE person SET active = 1")

with get_db().locked(f"person-{id}") as conn:   # same, but one thread at a time per key
    ...

close_db()                              # at the end of the program
```

PostgreSQL (`pip install "psycopg[binary]"`):

```python
import psycopg

from pratical import init_db

db = init_db(driver=psycopg, host="db.example.com", port=5432, dbname="app",
             user="app", password=DB_PASSWORD, pool_size=10)
```

MariaDB / MySQL (`pip install pymysql`):

```python
import pymysql

from pratical import init_db

db = init_db(driver=pymysql, host="db.example.com", port=3306, database="app",
             user="app", password=DB_PASSWORD, charset="utf8mb4", pool_size=10)
```

- `init_db()` once, then `get_db()` anywhere in the program; it fails at once if the database cannot be
  reached (unless `lazy=True`).
- The connection arguments (`host`, `user`, `password`, `ssl`...) are those of the database driver.
- `pool_size` (5): number of connections; `timeout` (30 s): how long to wait for a free connection.
- `recycle` (3600 s): age after which a connection is replaced, before the server drops it; `None` to keep it.
- `on_connect`: a function called with each new connection, e.g. to set session options.
- `lazy` (False): open each connection on its first use instead of at once, so that the program can start
  while the database is down; the errors are then raised by `connection()`.
- `ping` (None): SQL statement run on a connection before lending it, e.g. `"SELECT 1"` (`"SELECT 1 FROM DUAL"`
  for Oracle < 23); a connection dropped by the server is replaced by a new one instead of failing.
- `sqlite_wal` (True): with SQLite, switch the database to WAL journal mode, which is stored in the database
  file; `False` to leave a database you do not own as it is.
- `db.check()`: checks that the database can be reached.

```python
db = init_db(driver=pymysql, host="db.example.com", database="app", user="app", password=DB_PASSWORD,
             lazy=True, ping="SELECT 1")   # starts even if MariaDB is down, survives its restarts
```

### From a URL

The same pool, created from a URL in the SQLAlchemy format, e.g. read from a `DB_URL` environment variable.
Only the driver of the database has to be installed: its absence raises an `ImportError` that gives the
package to install.

```python
import logging

from pratical import get_db, init_db_url, mask_url, server_version

db = init_db_url(DB_URL, pool_size=10, lazy=True)    # once, at startup
logging.info(f"Database {mask_url(DB_URL)}: {server_version()}")   # 'MariaDB 11.8', password hidden
```

| Database | URL | Driver |
|---|---|---|
| MariaDB / MySQL | `mysql://user:pwd@host:3306/db?charset=utf8mb4` (also `mariadb://`, `mysql+pymysql://`) | `pymysql` |
| PostgreSQL | `postgresql://user:pwd@host:5432/db?sslmode=require` (also `postgres://`, `postgresql+psycopg://`) | `psycopg[binary]` |
| Oracle | `oracle://user:pwd@host:1521/?service_name=XE` (also `oracle+oracledb://`) | `oracledb` |
| SQL Server | `mssql://user:pwd@host:1433/db?driver=ODBC+Driver+18+for+SQL+Server` (also `mssql+pyodbc://`) | `pyodbc` |
| SQLite | `sqlite:///relative.db`, `sqlite:////absolute.db`, `sqlite://` (in memory) | none |

- The options after `?` are passed to the driver; the special characters of the user and password are
  URL-encoded (`@` → `%40`, `:` → `%3A`, `/` → `%2F`).
- `init_db_url(url, **options)`: the options are those of `init_db()`. `ping` defaults to the statement of the
  database (`SELECT 1`, `SELECT 1 FROM DUAL` for Oracle, none for SQLite); `False` disables it. Other driver
  arguments, which cannot be written in a URL (an `ssl` context...), are given as keywords and override the URL.
- `get_db().backend`: the database of the pool (`backend.key` is `"mysql"`, `"postgresql"`, `"oracle"`,
  `"mssql"` or `"sqlite"`; `backend.name` its human-readable name), `None` for a pool created by `init_db()`.
- `server_version(conn=None)`: name and version of the server, read on `conn` or on a connection of the pool.
- `mask_url(url)`: the URL with its password replaced by `***`, to write it in a log.
- `parse_db_url(url)`: the backend and the arguments of the driver, without connecting. Its errors (`ValueError`)
  and its `repr()` never contain the password.

### Usage example: query functions

Query functions to write in your own project. The placeholders depend on the database: `%s` or
`%(name)s` for PostgreSQL and MariaDB, `?` or `:name` for SQLite.

```python
import logging

from pratical import get_db


def fetch_all(sql: str, params: dict | tuple = ()) -> list[dict]:
    """Run a query and return the rows as dicts."""
    logging.analyze(f"SQL: {sql} | params={params}")
    with get_db().connection() as conn:
        cursor = conn.cursor()
        try:
            cursor.execute(sql, params)
            columns = [col[0] for col in cursor.description]
            return [dict(zip(columns, row)) for row in cursor.fetchall()]
        finally:
            cursor.close()


def fetch_one(sql: str, params: dict | tuple = ()) -> dict | None:
    """Like fetch_all(), but return only the first row, or None."""
    rows = fetch_all(sql, params)
    return rows[0] if rows else None


def execute(sql: str, params: dict | tuple | list = ()) -> int:
    """Run a write statement in its own transaction; return the number of rows affected.

    A list of parameter sets runs the statement once per set.
    """
    logging.analyze(f"SQL: {sql} | params={params}")
    with get_db().connection() as conn:
        cursor = conn.cursor()
        try:
            if isinstance(params, list):
                cursor.executemany(sql, params)
            else:
                cursor.execute(sql, params)
            return cursor.rowcount
        finally:
            cursor.close()


rows = fetch_all("SELECT id, name FROM person WHERE name = %(name)s", {"name": "Ada"})   # list of dicts
row = fetch_one("SELECT * FROM person WHERE id = %s", (1,))                                # dict or None
count = execute("UPDATE person SET name = %(name)s WHERE id = %(id)s", {"name": "Ada", "id": 1})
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
- when `token` is given, every request must send `Authorization: Bearer <token>`, except `/version`
  and `/health`;
- CORS, for the clients running in a browser (see below).

### CORS

CORS only matters for the clients that call the server **from a browser** (MCP Inspector, a web
front end...). A server only called by other servers (e.g. the backend of Open WebUI) does not need it.
`build_app()` sets it with `cors_origins`:

| `cors_origins` | Result |
|---|---|
| `"*"` (default) | every origin is allowed |
| `["https://chat.example.com"]` or `"https://a.example.com, https://b.example.com"` | only these origins |
| `None`, `""` or `[]` | CORS disabled: no `Access-Control-*` header |

```python
import os

# MCP_CORS_ORIGINS="" disables CORS, "*" allows every origin, "https://a, https://b" restricts it
app = build_app(mcp, token=MCP_TOKEN, host=MCP_HOST, cors_origins=os.getenv("MCP_CORS_ORIGINS", "*"))
```

`parse_origins()` gives the normalized origins, as `build_app()` uses them: blanks, empty items,
duplicates and trailing `/` are removed, and `*` among other origins means every origin.

```python
from pratical.mcp import parse_origins

parse_origins("https://a.example.com/, https://b.example.com")   # ('https://a.example.com', 'https://b.example.com')
parse_origins("")                                                # (): CORS disabled
```

The allowed origins (or `CORS disabled`) are logged at SECURITY level when the app is built. With a
token, the CORS preflight requests (`OPTIONS` with an `Access-Control-Request-Method` header) are let
through without it only when CORS is enabled; any other `OPTIONS` request needs the token.

### Authentication on any Starlette application

The authentication can also be added to any Starlette application:

```python
from pratical.mcp import TokenAuthMiddleware

app.add_middleware(TokenAuthMiddleware, token=TOKEN, public_paths=("/version", "/health"))
```

`allow_preflight=False` makes the CORS preflight requests need the token too (for an application
without CORS).

### uvicorn logs

`uvicorn_log_config()` shows the uvicorn logs with the same format as the rest of the program.

## Development

```bash
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt   # the library in editable mode, every extra, test, build and quality tools
.venv/bin/python -m unittest                # run the tests
.venv/bin/flake8 pratical tests             # check the code (configuration in .flake8)
```

## License

MIT, see [LICENSE](LICENSE).
