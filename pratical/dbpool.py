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


class SingletonMeta(type):
    """Metaclass: a single instance per class, created on the first call, thread-safe."""
    _lock = threading.Lock()

    def __call__(cls, *args: Any, **kwargs: Any) -> Any:
        with SingletonMeta._lock:
            if cls.__dict__.get("_instance") is None:
                cls._instance = super().__call__(*args, **kwargs)
        return cls._instance


class DBPool(metaclass=SingletonMeta):
    """
    Connection pool for any database supported by SQLAlchemy and its Python driver
    (MariaDB/MySQL, PostgreSQL, SQL Server, Oracle, SQLite...). The database is chosen by the URL only.

    Singleton: the first call creates the pool, the next ones return it (their arguments are ignored).
    close() disposes of the pool and allows a new one to be created.
    """
    _instance: "DBPool | None" = None

    def __init__(self, url: str, pool_size: int = 10, timeout: int = 30) -> None:
        if _is_memory_sqlite(url):
            # in-memory SQLite: one database per connection, so a single connection shared by every thread
            self.engine = create_engine(url, poolclass=StaticPool, connect_args={"check_same_thread": False})
        else:
            self.engine = create_engine(
                url,
                pool_size=pool_size,
                max_overflow=0,        # never more than pool_size connections
                pool_timeout=timeout,  # seconds to wait for a free connection
                pool_pre_ping=True,    # dead connections are replaced transparently
                pool_recycle=3600,     # renew connections before the server closes them (MariaDB wait_timeout...)
            )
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
        with SingletonMeta._lock:
            if type(self).__dict__.get("_instance") is self:
                type(self)._instance = None


def init_db(url: str, pool_size: int = 10, timeout: int = 30) -> DBPool:
    """Create the pool once, at startup."""
    return DBPool(url=url, pool_size=pool_size, timeout=timeout)


def get_db() -> DBPool:
    """The pool created by init_db()."""
    if DBPool._instance is None:
        raise RuntimeError("Database pool not initialised: call init_db() at startup.")
    return DBPool._instance


def close_db() -> None:
    """Close the pool created by init_db(), if any."""
    if DBPool._instance is not None:
        DBPool._instance.close()
