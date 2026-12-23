"""
Connection pool for any DB-API 2.0 (PEP 249) driver: sqlite3 by default, pymysql, psycopg, oracledb...

Only the standard library is used: the driver of the database is the only thing to install
(none for SQLite). Call init_db() once at startup, then get_db() everywhere.
"""
import sqlite3
import threading
import time
from contextlib import contextmanager
from queue import Empty, Full, Queue
from types import ModuleType
from typing import Any, Callable, Iterator

from .singletons import Singleton

__all__ = ["DBPool", "init_db", "get_db", "close_db"]

Connection = Any   # a DB-API 2.0 connection object, whatever the driver


def _is_memory_sqlite(database: str | None) -> bool:
    """True for a private in-memory SQLite database (':memory:', ''), which only one connection can see."""
    return database in (None, "", ":memory:")


class DBPool(Singleton):
    """
    Pool of DB-API 2.0 connections, shared by every thread of the program.

    Singleton: the first call creates the pool, the next ones return it (their arguments are ignored).
    close() closes the connections and allows a new pool to be created.
    """

    def __init__(self, database: str | None = None, /, *, pool_size: int = 5, timeout: float = 30,
                 driver: ModuleType | Callable[..., Connection] = sqlite3,
                 on_connect: Callable[[Connection], None] | None = None,
                 recycle: float | None = 3600, **kwargs: Any) -> None:
        """Open the `pool_size` connections at once: fails immediately if the database cannot be reached.

        - `database`: first positional argument of the connect() function of the driver (SQLite path or
          'file:...' URI, psycopg conninfo...); omit it for drivers that take keywords only (pymysql);
        - `driver`: DB-API module (sqlite3, pymysql, psycopg...) or any function that returns a connection;
        - `timeout`: seconds to wait for a free connection;
        - `on_connect`: called with each new connection (PRAGMA, SET NAMES, session settings...);
        - `recycle`: seconds after which a connection is replaced, before the server drops it (MariaDB
          wait_timeout...); None to keep the connections forever;
        - `kwargs`: keyword arguments of the connect() function of the driver (host, user, charset, ssl...).

        With sqlite3, the connections are shared between threads (`check_same_thread=False`), 'file:' URIs
        are accepted, WAL journal mode is enabled, and a private in-memory database (':memory:', the
        default) uses a single connection, since each connection would otherwise see its own database.
        """
        if pool_size < 1:
            raise ValueError("pool_size must be at least 1")
        self.driver = driver
        self.timeout = timeout
        self.recycle = recycle
        self.on_connect = on_connect
        self._sqlite = driver is sqlite3
        args: tuple = () if database is None else (database,)
        if self._sqlite:
            if database is None:
                args = (":memory:",)
            kwargs = {"check_same_thread": False, "uri": str(args[0]).startswith("file:"), **kwargs}
            if _is_memory_sqlite(args[0]):
                pool_size = 1
                self.recycle = None   # a new connection would be a new, empty database
        self._connect_args = args
        self._connect_kwargs = kwargs
        self.pool_size = pool_size
        self._pool: Queue[tuple[Connection, float]] = Queue(maxsize=pool_size)
        self._closed = False
        # one lock per business key, see locked()
        self._id_locks: dict[Any, threading.Lock] = {}
        self._id_locks_guard = threading.Lock()
        try:
            for _ in range(pool_size):
                self._pool.put(self._new_entry())
        except BaseException:
            self._close_all()
            raise

    @property
    def paramstyle(self) -> str | None:
        """Placeholder style of the driver module ('qmark', 'format', 'pyformat'...), see PEP 249; None if unknown."""
        return getattr(self.driver, "paramstyle", None)

    def _connect(self) -> Connection:
        """Open a new connection with the driver."""
        connect = getattr(self.driver, "connect", self.driver)   # DB-API module, or the connect function itself
        conn = connect(*self._connect_args, **self._connect_kwargs)
        try:
            if self._sqlite and not _is_memory_sqlite(self._connect_args[0]):
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=NORMAL")
            if self.on_connect is not None:
                self.on_connect(conn)
                conn.commit()
        except BaseException:
            conn.close()
            raise
        return conn

    def _new_entry(self) -> tuple[Connection, float]:
        """A new connection and its creation time."""
        return self._connect(), time.monotonic()

    @staticmethod
    def _close_quietly(conn: Connection) -> None:
        """Close a connection, ignoring the errors of an already broken one."""
        try:
            conn.close()
        except Exception:
            pass

    def _acquire(self) -> tuple[Connection, float]:
        """Take a connection from the pool, renewed if older than `recycle`."""
        if self._closed:
            raise RuntimeError("Database pool is closed.")
        try:
            conn, created = self._pool.get(timeout=self.timeout)
        except Empty:
            raise TimeoutError(f"No free database connection after {self.timeout} s "
                               f"(pool_size={self.pool_size}).") from None
        expired = self.recycle is not None and time.monotonic() - created > self.recycle
        if expired or isinstance(conn, _LostConnection):
            self._close_quietly(conn)
            try:
                return self._new_entry()
            except BaseException:
                self._replace_later()
                raise
        return conn, created

    def _replace_later(self) -> None:
        """Give the slot of a lost connection back, as an expired entry renewed at the next acquire."""
        if self._closed:
            return
        try:
            self._pool.put_nowait((_LostConnection(), float("-inf")))
        except Full:   # pragma: no cover - the pool never holds more than pool_size entries
            pass

    def _release(self, entry: tuple[Connection, float]) -> None:
        """Put a connection back in the pool, or close it if the pool was closed meanwhile."""
        if self._closed:
            self._close_quietly(entry[0])
        else:
            self._pool.put(entry)

    def check(self) -> None:
        """Open and close a new connection: fails if the database, the driver or the credentials are wrong."""
        if self._sqlite and _is_memory_sqlite(self._connect_args[0]):
            with self.connection():
                return
        self._close_quietly(self._connect())

    def _get_lock(self, key: Any) -> threading.Lock:
        """The lock of a business key, created on first use."""
        with self._id_locks_guard:
            if key not in self._id_locks:
                self._id_locks[key] = threading.Lock()
            return self._id_locks[key]

    @contextmanager
    def connection(self) -> Iterator[Connection]:
        """One transaction per use: committed at the end, rolled back on error, whatever the driver.

        A connection whose rollback fails (lost connection) is replaced by a new one.
        """
        entry = self._acquire()
        conn = entry[0]
        try:
            yield conn
            conn.commit()
        except BaseException:
            try:
                conn.rollback()
            except Exception:   # lost connection: replace it, but raise the original error
                self._close_quietly(conn)
                self._replace_later()
            else:
                self._release(entry)
            raise
        self._release(entry)

    @contextmanager
    def locked(self, key: Any) -> Iterator[Connection]:
        """Like connection(), but only one thread at a time per `key` (in this process only)."""
        with self._get_lock(key):
            with self.connection() as conn:
                yield conn

    def _close_all(self) -> None:
        """Close the connections waiting in the pool."""
        while True:
            try:
                conn, _ = self._pool.get_nowait()
            except Empty:
                return
            self._close_quietly(conn)

    def close(self) -> None:
        """Close every connection of the pool (the borrowed ones when given back) and forget the singleton."""
        self._closed = True
        self._close_all()
        cls = type(self)
        with cls._lock:   # lock of the singletons (reentrant): check and reset in one step
            if cls.get_instance() is self:
                cls.reset_instance()


class _LostConnection:
    """Placeholder for a connection that was lost: always expired, so renewed at the next acquire."""

    def close(self) -> None:
        """Nothing to close."""


def init_db(database: str | None = None, /, *, pool_size: int = 5, timeout: float = 30,
            driver: ModuleType | Callable[..., Connection] = sqlite3,
            on_connect: Callable[[Connection], None] | None = None,
            recycle: float | None = 3600, **kwargs: Any) -> DBPool:
    """Create the pool once, at startup; the arguments are those of DBPool."""
    return DBPool(database, pool_size=pool_size, timeout=timeout, driver=driver,
                  on_connect=on_connect, recycle=recycle, **kwargs)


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
