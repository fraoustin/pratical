"""
Tests unitaires pour pratical/dbpool.py.

Utilise sqlite3 (bibliotheque standard) dans un dossier temporaire, et un faux pilote DB-API pour
le chemin generique : aucun serveur ni dependance n'est necessaire.
"""
import logging
import os
import sqlite3
import tempfile
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock

from pratical import dbpool
from pratical.dbpool import DBPool, close_db, get_db, init_db


class CustomConnection(sqlite3.Connection):
    """Classe de connexion sqlite3 passee au pilote par l'argument `factory`."""


# Fonctions d'exemple du README (section "Connection pool"), recopiees a l'identique :
# les tests ci-dessous verifient aussi que la documentation fonctionne.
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


class FakeCursor:
    """Curseur DB-API minimal : execute() echoue si la connexion est morte (`dead`)."""

    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=None):
        if self.conn.dead:
            raise OSError("server has gone away")
        self.conn.executed.append(sql)

    def fetchall(self):
        return [(1,)]

    def close(self):
        pass


class FakeConnection:
    """Connexion DB-API minimale qui enregistre les appels."""

    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        self.commits = 0
        self.rollbacks = 0
        self.closed = False
        self.broken = False
        self.dead = False
        self.executed = []

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.commits += 1

    def rollback(self):
        if self.broken:
            raise OSError("connection lost")
        self.rollbacks += 1

    def close(self):
        self.closed = True


def fake_driver():
    """Faux module DB-API : connect() cree une FakeConnection, gardee dans `created`."""
    created = []

    def connect(*args, **kwargs):
        conn = FakeConnection(*args, **kwargs)
        created.append(conn)
        return conn

    return SimpleNamespace(connect=connect, paramstyle="pyformat", created=created)


class DBPoolTestCase(unittest.TestCase):
    """Cree un pool SQLite (fichier temporaire) neuf pour chaque test et le ferme ensuite."""

    def setUp(self):
        close_db()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmpdir.name, "test.db")
        self.db = init_db(self.path, pool_size=2, timeout=5)
        execute("CREATE TABLE person (id INTEGER PRIMARY KEY, name TEXT NOT NULL)")

    def tearDown(self):
        close_db()
        self.tmpdir.cleanup()


class TestSingleton(DBPoolTestCase):
    def test_init_db_returns_the_same_instance(self):
        self.assertIs(init_db(":memory:"), self.db)
        self.assertIs(DBPool(self.path), self.db)
        self.assertIs(get_db(), self.db)

    def test_dbpool_is_a_singleton_class(self):
        import pratical
        self.assertTrue(issubclass(DBPool, pratical.Singleton))
        self.assertIs(DBPool.get_instance(), self.db)

    def test_get_db_before_init_raises(self):
        close_db()
        with self.assertRaises(RuntimeError):
            get_db()

    def test_close_allows_a_new_pool(self):
        self.db.close()
        other = init_db(self.path)
        self.addCleanup(other.close)
        self.assertIsNot(other, self.db)

    def test_close_db_without_pool_does_nothing(self):
        close_db()
        close_db()

    def test_closed_pool_refuses_connections(self):
        self.db.close()
        with self.assertRaises(RuntimeError):
            with self.db.connection():
                pass

    def test_package_exposes_dbpool_names(self):
        import pratical
        self.assertIs(pratical.init_db, init_db)
        self.assertIs(pratical.get_db, get_db)
        self.assertIs(pratical.close_db, close_db)
        self.assertIs(pratical.DBPool, DBPool)

    def test_no_sqlalchemy(self):
        self.assertFalse(hasattr(self.db, "engine"))
        with open(dbpool.__file__, encoding="utf-8") as f:
            self.assertNotIn("import sqlalchemy", f.read().lower())

    def test_query_helpers_are_not_part_of_the_library(self):
        import pratical
        for name in ("fetch_all", "fetch_one", "execute"):
            self.assertFalse(hasattr(dbpool, name), name)
            with self.assertRaises(AttributeError):
                getattr(pratical, name)


class TestReadmeExamples(DBPoolTestCase):
    def test_execute_and_fetch_all(self):
        count = execute("INSERT INTO person (name) VALUES (:name)", [{"name": "Ada"}, {"name": "Alan"}])
        self.assertEqual(count, 2)
        rows = fetch_all("SELECT id, name FROM person ORDER BY id")
        self.assertEqual(rows, [{"id": 1, "name": "Ada"}, {"id": 2, "name": "Alan"}])

    def test_fetch_all_with_params(self):
        execute("INSERT INTO person (name) VALUES (?)", [("Ada",), ("Alan",)])
        self.assertEqual(fetch_all("SELECT name FROM person WHERE name = ?", ("Alan",)), [{"name": "Alan"}])
        self.assertEqual(fetch_all("SELECT name FROM person WHERE name = :name", {"name": "Ada"}),
                         [{"name": "Ada"}])

    def test_fetch_one(self):
        execute("INSERT INTO person (name) VALUES (:name)", {"name": "Ada"})
        self.assertEqual(fetch_one("SELECT name FROM person"), {"name": "Ada"})
        self.assertIsNone(fetch_one("SELECT name FROM person WHERE id = :id", {"id": 99}))

    def test_execute_returns_rowcount(self):
        execute("INSERT INTO person (name) VALUES (:name)", [{"name": "Ada"}, {"name": "Alan"}])
        self.assertEqual(execute("UPDATE person SET name = 'X'"), 2)
        self.assertEqual(execute("DELETE FROM person WHERE id = :id", {"id": 1}), 1)


class TestTransactions(DBPoolTestCase):
    def test_connection_commits_at_the_end(self):
        with self.db.connection() as conn:
            conn.execute("INSERT INTO person (name) VALUES ('Ada')")
        self.assertEqual(len(fetch_all("SELECT * FROM person")), 1)

    def test_connection_rolls_back_on_error(self):
        with self.assertRaises(ValueError):
            with self.db.connection() as conn:
                conn.execute("INSERT INTO person (name) VALUES ('Ada')")
                raise ValueError("cancel")
        self.assertEqual(fetch_all("SELECT * FROM person"), [])

    def test_locked_commits_and_rolls_back(self):
        with self.db.locked("person") as conn:
            conn.execute("INSERT INTO person (name) VALUES ('Ada')")
        with self.assertRaises(ValueError):
            with self.db.locked("person") as conn:
                conn.execute("INSERT INTO person (name) VALUES ('Alan')")
                raise ValueError("cancel")
        self.assertEqual(fetch_all("SELECT name FROM person"), [{"name": "Ada"}])

    def test_locked_serialises_the_same_key(self):
        events = []

        def worker(name):
            with self.db.locked("person"):
                events.append(f"start {name}")
                time.sleep(0.05)
                events.append(f"end {name}")

        threads = [threading.Thread(target=worker, args=(n,)) for n in ("a", "b")]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        # jamais deux "start" consecutifs : les sections critiques ne se chevauchent pas
        self.assertEqual([e.split()[0] for e in events], ["start", "end", "start", "end"])

    def test_locked_uses_one_lock_per_key(self):
        self.assertIs(self.db._get_lock("a"), self.db._get_lock("a"))
        self.assertIsNot(self.db._get_lock("a"), self.db._get_lock("b"))

    def test_connections_are_given_back(self):
        for _ in range(5):   # pool_size=2 : bloquerait si une connexion n'etait pas rendue
            with self.db.connection():
                pass
        self.assertEqual(self.db._pool.qsize(), 2)

    def test_threads_share_the_pool(self):
        errors = []

        def worker(i):
            try:
                execute("INSERT INTO person (name) VALUES (?)", (f"n{i}",))
            except Exception as err:
                errors.append(err)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(10)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertEqual(fetch_one("SELECT COUNT(*) AS n FROM person"), {"n": 10})


class TestPool(DBPoolTestCase):
    def test_timeout_when_no_free_connection(self):
        close_db()
        db = init_db(self.path, pool_size=1, timeout=0.1)
        with db.connection():
            with self.assertRaises(TimeoutError):
                with db.connection():
                    pass

    def test_sqlite_options(self):
        with self.db.connection() as conn:
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "wal")
            self.assertEqual(conn.execute("PRAGMA synchronous").fetchone()[0], 1)   # NORMAL
        self.assertEqual(self.db.pool_size, 2)
        self.assertEqual(self.db.paramstyle, "qmark")

    def test_check_succeeds_on_valid_database(self):
        self.db.check()

    def test_invalid_pool_size(self):
        close_db()
        with self.assertRaises(ValueError):
            init_db(self.path, pool_size=0)
        self.assertIsNone(DBPool.get_instance())

    def test_unreachable_database_fails_at_init(self):
        close_db()
        with self.assertRaises(sqlite3.OperationalError):
            init_db("/nonexistent_dir_for_pratical_tests/test.db")
        self.assertIsNone(DBPool.get_instance())

    def test_file_uri_errors_are_raised(self):
        close_db()
        with self.assertRaises(sqlite3.OperationalError):
            DBPool("file:/nonexistent_dir_for_pratical_tests/x.db?mode=ro")

    def test_recycle_renews_old_connections(self):
        close_db()
        db = init_db(self.path, pool_size=1, recycle=0)
        with db.connection() as first:
            pass
        time.sleep(0.01)
        with db.connection() as second:
            pass
        self.assertIsNot(first, second)
        with self.assertRaises(sqlite3.ProgrammingError):   # l'ancienne connexion a ete fermee
            first.execute("SELECT 1")

    def test_without_recycle_connections_are_kept(self):
        close_db()
        db = init_db(self.path, pool_size=1, recycle=None)
        with db.connection() as first:
            pass
        with db.connection() as second:
            pass
        self.assertIs(first, second)


class TestSQLiteVariants(unittest.TestCase):
    def setUp(self):
        close_db()
        self.addCleanup(close_db)

    def test_memory_database_uses_a_single_shared_connection(self):
        for database in (None, ":memory:"):
            db = DBPool(database, pool_size=5)
            self.assertEqual(db.pool_size, 1)
            self.assertIsNone(db.recycle)
            db.check()
            execute("CREATE TABLE t (x INTEGER)")
            execute("INSERT INTO t (x) VALUES (1)")
            result = []
            thread = threading.Thread(target=lambda: result.append(fetch_all("SELECT x FROM t")))
            thread.start()
            thread.join()
            self.assertEqual(result, [[{"x": 1}]])
            close_db()

    def test_shared_cache_memory_uri(self):
        db = init_db("file:pratical_tests?mode=memory&cache=shared", pool_size=3)
        self.assertEqual(db.pool_size, 3)
        execute("CREATE TABLE t (x INTEGER)")
        execute("INSERT INTO t (x) VALUES (1)")
        self.assertEqual(fetch_all("SELECT x FROM t"), [{"x": 1}])

    def test_kwargs_reach_the_driver(self):
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        db = init_db(os.path.join(tmpdir.name, "test.db"), factory=CustomConnection)
        with db.connection() as conn:
            self.assertIsInstance(conn, CustomConnection)

    def test_sqlite_defaults_for_threads_and_uri(self):
        db = init_db(factory=CustomConnection)
        self.assertFalse(db._connect_kwargs["check_same_thread"])
        self.assertFalse(db._connect_kwargs["uri"])

    def test_on_connect_is_called_for_each_connection(self):
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        seen = []

        def on_connect(conn):
            conn.execute("PRAGMA foreign_keys=ON")
            seen.append(conn)

        db = init_db(os.path.join(tmpdir.name, "test.db"), pool_size=3, on_connect=on_connect)
        self.assertEqual(len(seen), 3)
        with db.connection() as conn:
            self.assertEqual(conn.execute("PRAGMA foreign_keys").fetchone()[0], 1)

    def test_on_connect_error_closes_the_connection(self):
        def on_connect(conn):
            raise ValueError("bad setup")

        with self.assertRaises(ValueError):
            init_db(on_connect=on_connect)
        self.assertIsNone(DBPool.get_instance())


class TestGenericDriver(unittest.TestCase):
    """Chemin generique, avec un faux pilote DB-API (pymysql, psycopg... en vrai)."""

    def setUp(self):
        close_db()
        self.addCleanup(close_db)
        self.driver = fake_driver()

    def test_module_driver_receives_the_arguments(self):
        db = init_db(driver=self.driver, pool_size=3, host="db", user="app", charset="utf8mb4")
        self.assertEqual(len(self.driver.created), 3)
        conn = self.driver.created[0]
        self.assertEqual(conn.args, ())
        self.assertEqual(conn.kwargs, {"host": "db", "user": "app", "charset": "utf8mb4"})
        self.assertEqual(db.paramstyle, "pyformat")

    def test_database_is_the_first_positional_argument(self):
        init_db("dbname=app user=app", driver=self.driver)
        self.assertEqual(self.driver.created[0].args, ("dbname=app user=app",))

    def test_database_keyword_is_passed_to_the_driver(self):
        init_db(driver=self.driver, database="app")   # pymysql.connect(database=...)
        self.assertEqual(self.driver.created[0].kwargs, {"database": "app"})

    def test_callable_driver(self):
        db = init_db(driver=lambda **kw: FakeConnection(**kw), pool_size=1, host="h")
        self.assertIsNone(db.paramstyle)
        with db.connection() as conn:
            self.assertEqual(conn.kwargs, {"host": "h"})

    def test_commit_and_rollback(self):
        db = init_db(driver=self.driver, pool_size=1)
        with db.connection() as conn:
            pass
        self.assertEqual((conn.commits, conn.rollbacks), (1, 0))
        with self.assertRaises(KeyError):
            with db.connection():
                raise KeyError("x")
        self.assertEqual((conn.commits, conn.rollbacks), (1, 1))
        self.assertFalse(conn.closed)

    def test_lost_connection_is_replaced(self):
        db = init_db(driver=self.driver, pool_size=1, recycle=None)
        with self.assertRaises(KeyError):
            with db.connection() as conn:
                conn.broken = True
                raise KeyError("x")
        self.assertTrue(conn.closed)
        with db.connection() as new:
            pass
        self.assertIsNot(new, conn)
        self.assertEqual(len(self.driver.created), 2)

    def test_failed_reconnection_keeps_the_slot(self):
        db = init_db(driver=self.driver, pool_size=1, recycle=0)
        time.sleep(0.01)
        with mock.patch.object(self.driver, "connect", side_effect=OSError("down")):
            with self.assertRaises(OSError):
                with db.connection():
                    pass
        with db.connection():   # le serveur est revenu : une nouvelle connexion est ouverte
            pass

    def test_init_failure_closes_the_opened_connections(self):
        calls = []

        def connect(**kw):
            if len(calls) == 2:
                raise OSError("too many connections")
            calls.append(FakeConnection())
            return calls[-1]

        with self.assertRaises(OSError):
            init_db(driver=connect, pool_size=3)
        self.assertTrue(all(c.closed for c in calls))
        self.assertIsNone(DBPool.get_instance())

    def test_check_opens_and_closes_a_new_connection(self):
        db = init_db(driver=self.driver, pool_size=1)
        db.check()
        self.assertEqual(len(self.driver.created), 2)
        self.assertTrue(self.driver.created[-1].closed)

    def test_close_closes_free_and_borrowed_connections(self):
        db = init_db(driver=self.driver, pool_size=2)
        with db.connection() as borrowed:
            db.close()
            free = [c for c in self.driver.created if c is not borrowed]
            self.assertTrue(all(c.closed for c in free))
            self.assertFalse(borrowed.closed)
        self.assertTrue(borrowed.closed)
        self.assertIsNone(DBPool.get_instance())


class TestLazy(unittest.TestCase):
    """Option lazy : aucune connexion a la creation du pool, chacune a sa premiere utilisation."""

    def setUp(self):
        close_db()
        self.addCleanup(close_db)
        self.driver = fake_driver()

    def test_no_connection_is_opened_at_init(self):
        db = init_db(driver=self.driver, pool_size=3, lazy=True)
        self.assertEqual(self.driver.created, [])
        self.assertEqual(db._pool.qsize(), 3)

    def test_connections_are_opened_on_first_use(self):
        db = init_db(driver=self.driver, pool_size=2, lazy=True)
        with db.connection() as first:
            with db.connection() as second:
                self.assertIsNot(first, second)
        self.assertEqual(len(self.driver.created), 2)
        with db.connection() as again:   # deja ouverte : reutilisee
            pass
        self.assertIn(again, (first, second))
        self.assertEqual(len(self.driver.created), 2)

    def test_pool_is_created_while_the_database_is_down(self):
        with mock.patch.object(self.driver, "connect", side_effect=OSError("down")):
            db = init_db(driver=self.driver, pool_size=1, lazy=True)
            with self.assertRaises(OSError):
                with db.connection():
                    pass
        with db.connection():   # le serveur est revenu : l'emplacement n'a pas ete perdu
            pass
        self.assertEqual(len(self.driver.created), 1)

    def test_lazy_sqlite_file(self):
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        path = os.path.join(tmpdir.name, "lazy.db")
        init_db(path, pool_size=2, lazy=True)
        self.assertFalse(os.path.exists(path))   # aucune connexion : le fichier n'est pas encore cree
        execute("CREATE TABLE t (x INTEGER)")
        self.assertTrue(os.path.exists(path))

    def test_lazy_memory_database(self):
        db = init_db(":memory:", lazy=True)
        self.assertEqual(db.pool_size, 1)
        execute("CREATE TABLE t (x INTEGER)")
        execute("INSERT INTO t (x) VALUES (1)")
        self.assertEqual(fetch_all("SELECT x FROM t"), [{"x": 1}])


class TestPing(unittest.TestCase):
    """Option ping : la connexion est testee avant d'etre pretee, et remplacee si elle est morte."""

    def setUp(self):
        close_db()
        self.addCleanup(close_db)
        self.driver = fake_driver()

    def test_without_ping_nothing_is_run(self):
        db = init_db(driver=self.driver, pool_size=1)
        with db.connection() as conn:
            pass
        self.assertEqual(conn.executed, [])
        self.assertIsNone(db.ping)

    def test_living_connection_is_kept(self):
        db = init_db(driver=self.driver, pool_size=1, ping="SELECT 1")
        with db.connection() as first:
            pass
        with db.connection() as second:
            pass
        self.assertIs(first, second)
        self.assertEqual(first.executed, ["SELECT 1", "SELECT 1"])
        self.assertEqual(first.rollbacks, 2)   # le travail de l'appelant commence dans une transaction neuve

    def test_dead_connection_is_replaced(self):
        db = init_db(driver=self.driver, pool_size=1, ping="SELECT 1")
        self.driver.created[0].dead = True
        with db.connection() as conn:
            pass
        self.assertIsNot(conn, self.driver.created[0])
        self.assertTrue(self.driver.created[0].closed)
        self.assertEqual(len(self.driver.created), 2)

    def test_dead_connection_and_server_down(self):
        db = init_db(driver=self.driver, pool_size=1, ping="SELECT 1")
        self.driver.created[0].dead = True
        with mock.patch.object(self.driver, "connect", side_effect=OSError("down")):
            with self.assertRaises(OSError):
                with db.connection():
                    pass
        with db.connection():   # le serveur est revenu : l'emplacement n'a pas ete perdu
            pass

    def test_ping_with_sqlite(self):
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        init_db(os.path.join(tmpdir.name, "ping.db"), pool_size=1, ping="SELECT 1")
        execute("CREATE TABLE t (x INTEGER)")
        execute("INSERT INTO t (x) VALUES (1)")
        self.assertEqual(fetch_all("SELECT x FROM t"), [{"x": 1}])


class TestSQLiteWal(unittest.TestCase):
    """Option sqlite_wal : le mode WAL est enregistre dans le fichier de la base."""

    def setUp(self):
        close_db()
        self.addCleanup(close_db)
        self.tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmpdir.cleanup)
        self.path = os.path.join(self.tmpdir.name, "wal.db")

    def journal_mode(self):
        conn = sqlite3.connect(self.path)
        try:
            return conn.execute("PRAGMA journal_mode").fetchone()[0]
        finally:
            conn.close()

    def test_wal_by_default(self):
        init_db(self.path)
        close_db()
        self.assertEqual(self.journal_mode(), "wal")

    def test_database_left_as_it_is(self):
        init_db(self.path, sqlite_wal=False)
        execute("CREATE TABLE t (x INTEGER)")
        close_db()
        self.assertEqual(self.journal_mode(), "delete")


if __name__ == "__main__":
    unittest.main()
