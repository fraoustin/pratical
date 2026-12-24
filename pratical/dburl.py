"""
Connection pool created from a database URL, in the SQLAlchemy format:
mysql://, mariadb://, postgresql://, oracle://, mssql://, sqlite://.

Only the standard library is used: the driver of the database (pymysql, psycopg, oracledb, pyodbc;
none for SQLite) is imported when the pool is created, and its absence gives the package to install.
"""
import importlib
import os
import re
import sqlite3
from dataclasses import dataclass, field
from typing import Any, Callable
from urllib.parse import parse_qsl, unquote, urlsplit

from .dbpool import DBPool, Connection, get_db, init_db

__all__ = ["Backend", "BACKENDS", "DBUrl", "parse_db_url", "mask_url", "init_db_url", "server_version"]


################ backends #############################################

@dataclass(frozen=True)
class Backend:
    """A database engine: its DB-API driver, the statement that checks a connection, how to read its version."""
    key: str                    # key in BACKENDS, e.g. 'postgresql'
    name: str                   # human-readable name, e.g. 'PostgreSQL'
    driver: str                 # module of the DB-API driver
    package: str                # pip package of the driver
    ping: str | None            # statement that checks a pooled connection (None: no server to lose)
    version_sql: str | None     # statement returning the server version (None: read elsewhere)


BACKENDS = {
    "mysql": Backend("mysql", "MySQL", "pymysql", "pymysql", "SELECT 1", "SELECT VERSION()"),
    "postgresql": Backend("postgresql", "PostgreSQL", "psycopg", "psycopg[binary]", "SELECT 1", "SHOW server_version"),
    "oracle": Backend("oracle", "Oracle", "oracledb", "oracledb", "SELECT 1 FROM DUAL", None),
    "mssql": Backend("mssql", "Microsoft SQL Server", "pyodbc", "pyodbc", "SELECT 1",
                     "SELECT CAST(SERVERPROPERTY('ProductVersion') AS VARCHAR(32))"),
    "sqlite": Backend("sqlite", "SQLite", "sqlite3", "", None, None),
}

# URL scheme (dialect or dialect+driver, as in SQLAlchemy) -> key of BACKENDS
_SCHEMES = {
    "mysql": "mysql", "mysql+pymysql": "mysql", "mariadb": "mysql", "mariadb+pymysql": "mysql",
    "postgresql": "postgresql", "postgresql+psycopg": "postgresql", "postgres": "postgresql",
    "oracle": "oracle", "oracle+oracledb": "oracle",
    "mssql": "mssql", "mssql+pyodbc": "mssql",
    "sqlite": "sqlite",
}


################ URL ##################################################

@dataclass(frozen=True)
class DBUrl:
    """A parsed database URL: the backend (database engine) and the arguments of the connect() function of its driver.

    `database` and `kwargs` may contain the password: they are left out of repr().
    """
    backend: Backend
    name: str                                               # database name (file name for SQLite)
    database: str | None = field(default=None, repr=False)  # first positional argument of connect()
    kwargs: dict[str, Any] = field(default_factory=dict, repr=False)


def _option(value: str) -> str | int:
    """The options of a URL are strings: give the numbers to the driver as int (connect_timeout=10...)."""
    return int(value) if value.isdigit() else value


def parse_db_url(url: str) -> DBUrl:
    """Parse a database URL (SQLAlchemy format) into the backend and the arguments of its driver.

    - `mysql://user:pwd@host:3306/db?charset=utf8mb4` (also `mariadb://`, `mysql+pymysql://`): pymysql;
    - `postgresql://user:pwd@host:5432/db?sslmode=require` (also `postgres://`, `postgresql+psycopg://`): psycopg 3;
    - `oracle://user:pwd@host:1521/?service_name=XE` (or `/SERVICE` as path): oracledb;
    - `mssql://user:pwd@host:1433/db?driver=ODBC+Driver+18+for+SQL+Server`: pyodbc;
    - `sqlite:///relative.db`, `sqlite:////absolute.db`, `sqlite://` (in-memory database): sqlite3.

    The options after `?` are passed to the driver; the special characters of the user and password
    are URL-encoded ('@' -> %40). Raise ValueError, whose message never contains the password.
    """
    parts = urlsplit(url)
    key = _SCHEMES.get(parts.scheme.lower())
    if key is None:
        raise ValueError(f"Unsupported database scheme '{parts.scheme}': use one of {', '.join(sorted(_SCHEMES))}.")
    backend = BACKENDS[key]
    try:
        host, port = parts.hostname, parts.port
    except ValueError:
        raise ValueError("Invalid port in the database URL.") from None
    user = unquote(parts.username) if parts.username else None
    password = unquote(parts.password) if parts.password else None
    name = unquote(parts.path[1:]) if parts.path else ""
    options = {k: _option(v) for k, v in parse_qsl(parts.query)}

    if key == "sqlite":
        return DBUrl(backend, os.path.basename(name), name or ":memory:", options)
    if key == "mssql":   # ODBC connection string, the options of the URL (TrustServerCertificate...) included
        fields = {"DRIVER": "{" + str(options.pop("driver", "ODBC Driver 18 for SQL Server")) + "}",
                  "SERVER": f"{host},{port}" if port else host,
                  "DATABASE": name, "UID": user, "PWD": password, **options}
        return DBUrl(backend, name, ";".join(f"{k}={v}" for k, v in fields.items() if v not in (None, "")))
    if key == "oracle":
        name = str(options.pop("service_name", None) or name)
        kwargs = {"user": user, "password": password, "dsn": f"{host}:{port or 1521}/{name}"}
    else:
        kwargs = {"host": host, "port": port, "user": user, "password": password,
                  "database" if key == "mysql" else "dbname": name or None}
    kwargs.update(options)
    return DBUrl(backend, name, None, {k: v for k, v in kwargs.items() if v is not None})


def mask_url(url: str) -> str:
    """The URL with its password replaced by '***', to write it in a log."""
    parts = urlsplit(url)
    if parts.password is None:
        return url
    user = parts.netloc.rsplit("@", 1)[0].split(":", 1)[0]
    host = parts.netloc.rsplit("@", 1)[1]
    return parts._replace(netloc=f"{user}:***@{host}").geturl()


################ pool #################################################

def init_db_url(url: str, /, *, pool_size: int = 5, timeout: float = 30,
                on_connect: Callable[[Connection], None] | None = None,
                recycle: float | None = 3600, lazy: bool = False, ping: str | bool | None = True,
                sqlite_wal: bool = True, **kwargs: Any) -> DBPool:
    """Create the connection pool once, at startup, from a database URL (see parse_db_url).

    - `ping`: True for the statement of the backend ('SELECT 1', 'SELECT 1 FROM DUAL' for Oracle, none for
      SQLite), a string for another statement, False or None to lend the connections without checking them;
    - `kwargs`: other arguments of the driver, which cannot be written in a URL (ssl context...); they
      override the ones of the URL;
    - the other arguments are those of init_db().

    The backend is kept in `get_db().backend`. Raise ValueError for an invalid URL, ImportError when the
    driver is not installed (with the package to install).
    """
    parsed = parse_db_url(url)
    backend = parsed.backend
    try:
        driver = importlib.import_module(backend.driver)
    except ImportError:
        raise ImportError(f"The driver of {backend.name} is not installed: pip install '{backend.package}'") from None
    if ping is True:
        ping = backend.ping
    db = init_db(parsed.database, pool_size=pool_size, timeout=timeout, driver=driver, on_connect=on_connect,
                 recycle=recycle, lazy=lazy, ping=ping or None, sqlite_wal=sqlite_wal,
                 **{**parsed.kwargs, **kwargs})
    if db.backend is None:   # singleton: a second call returns the pool of the first one, unchanged
        db.backend = backend
    return db


def server_version(conn: Connection | None = None) -> str:
    """Name and version of the database server of the pool created by init_db_url(), e.g. 'MariaDB 11.8'.

    Read on `conn`, or on a connection of the pool when it is not given.
    """
    backend = get_db().backend
    if backend is None:
        raise RuntimeError("The pool was not created by init_db_url(): its backend is unknown.")
    if conn is None:
        with get_db().connection() as conn:
            return server_version(conn)
    if backend.key == "sqlite":
        version = sqlite3.sqlite_version
    elif backend.version_sql is None:   # oracledb gives the version on the connection
        version = str(conn.version)
    else:
        cursor = conn.cursor()
        try:
            cursor.execute(backend.version_sql)
            version = str(cursor.fetchone()[0])
        finally:
            cursor.close()
    name = "MariaDB" if "mariadb" in version.lower() else backend.name
    numbers = re.match(r"\d+(\.\d+)?", version)
    return f"{name} {numbers.group(0)}" if numbers else name
