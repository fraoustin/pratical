"""
Connection pool (SQLAlchemy) for any database: MariaDB/MySQL, PostgreSQL, SQL Server, Oracle, SQLite...

Optional module: install it with `pip install pratical[db]`, plus the driver of the database
(e.g. `pymysql`, `psycopg`). Call init_db() once at startup, then get_db() everywhere.
"""
import threading
from contextlib import contextmanager
from typing import Any, Iterator

try:
    from sqlalchemy import create_engine, make_url
    from sqlalchemy.pool import StaticPool
    from sqlalchemy.engine import Connection
except ImportError as err:   # pragma: no cover - depends on the installed extras
    raise ImportError("pratical.dbpool needs SQLAlchemy: pip install 'pratical[db]'") from err

from .singletons import Singleton

__all__ = ["DBPool", "init_db", "get_db", "close_db"]

DIALECT_NAMES = {
    "mysql": "MySQL",
    "mariadb": "MariaDB",
    "postgresql": "PostgreSQL",
    "mssql": "Microsoft SQL Server",
    "oracle": "Oracle",
    "sqlite": "SQLite",
}


def _is_memory_sqlite(url: str) -> bool:
    """True for an in-memory SQLite URL ('sqlite://', 'sqlite:///:memory:'), which needs a single shared connection."""
    parsed = make_url(url)
    return parsed.get_backend_name() == "sqlite" and parsed.database in (None, "", ":memory:")


class DBPool(Singleton):
    """
    Connection pool for any database supported by SQLAlchemy and its Python driver
    (MariaDB/MySQL, PostgreSQL, SQL Server, Oracle, SQLite...). The database is chosen by the URL only.

    Singleton: the first call creates the pool, the next ones return it (their arguments are ignored).
    close() disposes of the pool and allows a new one to be created.
    """
    def __init__(self, url: str, pool_size: int = 10, timeout: int = 30,
                 engine_args: dict[str, Any] | None = None, **kwargs: Any) -> None:
        """Create the pool.

        - `engine_args`: extra arguments of SQLAlchemy create_engine(), e.g. `{"fast_executemany": True}`
          (SQL Server with pyodbc) or `{"executemany_mode": "values_plus_batch"}` (psycopg2); they override
          the defaults of the pool (pool_pre_ping, pool_recycle...);
        - `kwargs`: arguments of the connect() function of the driver (SQLAlchemy connect_args),
          e.g. `charset="utf8mb4"`, `ssl={...}` for PyMySQL, `sslmode="require"` for psycopg. They are merged
          with the `connect_args` of `engine_args`, if any, and win over them.
        """
        options = dict(engine_args or {})
        connect_args = {**options.pop("connect_args", {}), **kwargs}
        if _is_memory_sqlite(url):
            # in-memory SQLite: one database per connection, so a single connection shared by every thread
            defaults: dict[str, Any] = {"poolclass": StaticPool}
            connect_args = {"check_same_thread": False, **connect_args}
        else:
            defaults = {
                "pool_size": pool_size,
                "max_overflow": 0,        # never more than pool_size connections
                "pool_timeout": timeout,  # seconds to wait for a free connection
                "pool_pre_ping": True,    # dead connections are replaced transparently
                "pool_recycle": 3600,     # renew connections before the server closes them (MariaDB wait_timeout...)
            }
        self.engine = create_engine(url, connect_args=connect_args, **{**defaults, **options})
        # one lock per business key, see locked()
        self._id_locks: dict[Any, threading.Lock] = {}
        self._id_locks_guard = threading.Lock()

    def check(self) -> None:
        """Open a real connection: fails immediately if the URL, the driver or the credentials are wrong."""
        with self.engine.connect():
            pass

    @property
    def dialect(self) -> str:
        """Human-readable name and version of the database, e.g. 'MariaDB 10.11'."""
        dialect = self.engine.dialect
        name = "mariadb" if getattr(dialect, "is_mariadb", False) else dialect.name
        label = DIALECT_NAMES.get(name, name)
        version = getattr(dialect, "server_version_info", None)
        if version:
            label += " " + ".".join(str(v) for v in version[:2] if isinstance(v, int))
        return label

    def _get_lock(self, key: Any) -> threading.Lock:
        """The lock of a business key, created on first use."""
        with self._id_locks_guard:
            if key not in self._id_locks:
                self._id_locks[key] = threading.Lock()
            return self._id_locks[key]

    @contextmanager
    def connection(self) -> Iterator[Connection]:
        """One transaction per use: committed at the end, rolled back on error, whatever the database."""
        with self.engine.begin() as conn:
            yield conn

    @contextmanager
    def locked(self, key: Any) -> Iterator[Connection]:
        """Like connection(), but only one thread at a time per `key` (in this process only)."""
        with self._get_lock(key):
            with self.engine.begin() as conn:
                yield conn

    def close(self) -> None:
        """Close every connection of the pool and forget the singleton."""
        self.engine.dispose()
        cls = type(self)
        with cls._lock:   # lock of the singletons (reentrant): check and reset in one step
            if cls.get_instance() is self:
                cls.reset_instance()


def init_db(url: str, pool_size: int = 10, timeout: int = 30,
            engine_args: dict[str, Any] | None = None, **kwargs: Any) -> DBPool:
    """Create the pool once, at startup; `engine_args` go to create_engine(), `kwargs` to the driver, see DBPool."""
    return DBPool(url=url, pool_size=pool_size, timeout=timeout, engine_args=engine_args, **kwargs)


def get_db() -> DBPool:
    """The pool created by init_db()."""
    pool = DBPool.get_instance()
    if pool is None:
        raise RuntimeError("Database pool not initialised: call init_db() at startup.")
    return pool


def close_db() -> None:
    """Close the pool created by init_db(), if any."""
    pool = DBPool.get_instance()
    if pool is not None:
        pool.close()
