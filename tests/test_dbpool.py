"""
Tests unitaires pour pratical/dbpool.py (extra `pratical[db]`).

Utilise une base SQLite dans un fichier temporaire : aucun serveur n'est necessaire.
Les tests sont ignores si SQLAlchemy n'est pas installe.
"""
import importlib.util
import logging
import os
import sqlite3
import tempfile
import threading
import time
import unittest

HAS_SQLALCHEMY = importlib.util.find_spec("sqlalchemy") is not None

if HAS_SQLALCHEMY:
    from sqlalchemy import text

    from pratical import dbpool
    from pratical.dbpool import DBPool, close_db, get_db, init_db

    class CustomConnection(sqlite3.Connection):
        """Classe de connexion sqlite3 passee au pilote par l'argument `factory`."""

    # Fonctions d'exemple du README (section "Connection pool"), recopiees a l'identique :
    # les tests ci-dessous verifient aussi que la documentation fonctionne.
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


@unittest.skipUnless(HAS_SQLALCHEMY, "SQLAlchemy n'est pas installe (pip install pratical[db])")
class DBPoolTestCase(unittest.TestCase):
    """Cree un pool SQLite neuf pour chaque test et le ferme ensuite."""

    def setUp(self):
        close_db()
        self.tmpdir = tempfile.TemporaryDirectory()
        self.url = f"sqlite:///{os.path.join(self.tmpdir.name, 'test.db')}"
        self.db = init_db(self.url, pool_size=2, timeout=5)
        execute("CREATE TABLE person (id INTEGER PRIMARY KEY, name TEXT NOT NULL)")

    def tearDown(self):
        close_db()
        self.tmpdir.cleanup()


class TestSingleton(DBPoolTestCase):
    def test_init_db_returns_the_same_instance(self):
        self.assertIs(init_db("sqlite://"), self.db)
        self.assertIs(DBPool(self.url), self.db)
        self.assertIs(get_db(), self.db)

    def test_dbpool_is_a_singleton_class(self):
        import pratical
        self.assertTrue(issubclass(DBPool, pratical.Singleton))
        self.assertFalse(hasattr(dbpool, "SingletonMeta"))
        self.assertIs(DBPool.get_instance(), self.db)

    def test_get_db_before_init_raises(self):
        close_db()
        with self.assertRaises(RuntimeError):
            get_db()

    def test_close_allows_a_new_pool(self):
        self.db.close()
        other = init_db(self.url)
        self.addCleanup(other.close)
        self.assertIsNot(other, self.db)

    def test_close_db_without_pool_does_nothing(self):
        close_db()
        close_db()

    def test_package_exposes_dbpool_names(self):
        import pratical
        self.assertIs(pratical.init_db, init_db)
        self.assertIs(pratical.get_db, get_db)
        self.assertIs(pratical.close_db, close_db)
        self.assertIs(pratical.DBPool, DBPool)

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
        self.assertIs(type(rows[0]), dict)

    def test_fetch_all_with_params(self):
        execute("INSERT INTO person (name) VALUES (:name)", [{"name": "Ada"}, {"name": "Alan"}])
        rows = fetch_all("SELECT name FROM person WHERE name = :name", {"name": "Alan"})
        self.assertEqual(rows, [{"name": "Alan"}])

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
            conn.exec_driver_sql("INSERT INTO person (name) VALUES ('Ada')")
        self.assertEqual(len(fetch_all("SELECT * FROM person")), 1)

    def test_connection_rolls_back_on_error(self):
        with self.assertRaises(ValueError):
            with self.db.connection() as conn:
                conn.exec_driver_sql("INSERT INTO person (name) VALUES ('Ada')")
                raise ValueError("cancel")
        self.assertEqual(fetch_all("SELECT * FROM person"), [])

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


class TestInfo(DBPoolTestCase):
    def test_check_succeeds_on_valid_database(self):
        self.db.check()

    def test_dialect_name_and_version(self):
        self.db.check()   # server_version_info is known once connected
        self.assertTrue(self.db.dialect.startswith("SQLite"))

    def test_dialect_names_cover_main_databases(self):
        for name in ("mysql", "mariadb", "postgresql", "mssql", "oracle", "sqlite"):
            self.assertIn(name, dbpool.DIALECT_NAMES)


@unittest.skipUnless(HAS_SQLALCHEMY, "SQLAlchemy n'est pas installe (pip install pratical[db])")
class TestMemorySQLite(unittest.TestCase):
    """SQLite en memoire : une seule connexion partagee, sinon chaque connexion aurait sa propre base."""

    def setUp(self):
        close_db()

    def tearDown(self):
        close_db()

    def test_memory_urls_are_detected(self):
        self.assertTrue(dbpool._is_memory_sqlite("sqlite://"))
        self.assertTrue(dbpool._is_memory_sqlite("sqlite:///:memory:"))
        self.assertFalse(dbpool._is_memory_sqlite("sqlite:////tmp/base.db"))
        self.assertFalse(dbpool._is_memory_sqlite("mysql+pymysql://user:pwd@host/base"))

    def test_memory_database_is_shared_between_connections_and_threads(self):
        db = init_db("sqlite://")
        db.check()
        execute("CREATE TABLE t (x INTEGER)")
        execute("INSERT INTO t (x) VALUES (1)")

        result = []
        thread = threading.Thread(target=lambda: result.append(fetch_all("SELECT x FROM t")))
        thread.start()
        thread.join()
        self.assertEqual(result, [[{"x": 1}]])
        self.assertTrue(db.dialect.startswith("SQLite"))


@unittest.skipUnless(HAS_SQLALCHEMY, "SQLAlchemy n'est pas installe (pip install pratical[db])")
class TestConnectArgs(unittest.TestCase):
    """Les arguments supplementaires de init_db() / DBPool() arrivent au connect() du pilote."""

    def setUp(self):
        close_db()
        self.addCleanup(close_db)

    @staticmethod
    def driver_connection(db):
        with db.engine.connect() as conn:
            return conn.connection.dbapi_connection

    def test_kwargs_reach_the_driver(self):
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        url = f"sqlite:///{os.path.join(tmpdir.name, 'test.db')}"
        db = init_db(url, pool_size=2, timeout=5, factory=CustomConnection)
        self.assertIsInstance(self.driver_connection(db), CustomConnection)

    def test_kwargs_with_dbpool_directly(self):
        db = DBPool("sqlite://", factory=CustomConnection)
        self.assertIsInstance(self.driver_connection(db), CustomConnection)

    def test_memory_sqlite_keeps_check_same_thread(self):
        db = init_db("sqlite://", factory=CustomConnection)
        self.assertIsInstance(self.driver_connection(db), CustomConnection)
        execute("CREATE TABLE t (x INTEGER)")
        errors = []

        def other_thread():
            try:
                fetch_all("SELECT x FROM t")
            except Exception as err:   # ProgrammingError si check_same_thread etait perdu
                errors.append(err)

        thread = threading.Thread(target=other_thread)
        thread.start()
        thread.join()
        self.assertEqual(errors, [])

    def test_without_kwargs(self):
        db = init_db("sqlite://")
        self.assertNotIsInstance(self.driver_connection(db), CustomConnection)


@unittest.skipUnless(HAS_SQLALCHEMY, "SQLAlchemy n'est pas installe (pip install pratical[db])")
class TestEngineArgs(unittest.TestCase):
    """`engine_args` est transmis a create_engine()."""

    def setUp(self):
        close_db()
        self.addCleanup(close_db)
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        self.url = f"sqlite:///{os.path.join(tmpdir.name, 'test.db')}"

    def test_engine_args_reach_create_engine(self):
        db = init_db(self.url, engine_args={"execution_options": {"app": "test"}})
        self.assertEqual(db.engine.get_execution_options()["app"], "test")

    def test_engine_args_override_the_defaults(self):
        db = init_db(self.url, engine_args={"pool_recycle": 60})
        self.assertEqual(db.engine.pool._recycle, 60)
        self.assertEqual(init_db(self.url).engine.pool._recycle, 60)   # singleton : meme pool
        close_db()
        self.assertEqual(init_db(self.url).engine.pool._recycle, 3600)  # valeur par defaut

    def test_pool_size_and_timeout_are_kept(self):
        db = DBPool(self.url, pool_size=3, timeout=7, engine_args={"execution_options": {"app": "test"}})
        self.assertEqual(db.engine.pool.size(), 3)
        self.assertEqual(db.engine.pool._timeout, 7)

    def test_argument_unknown_to_the_dialect_is_rejected(self):
        """fast_executemany n'existe que pour SQL Server : SQLAlchemy le refuse pour SQLite."""
        with self.assertRaises(TypeError):
            init_db(self.url, engine_args={"fast_executemany": True})
        self.assertIsNone(DBPool.get_instance())

    def test_connect_args_of_engine_args_are_merged_with_kwargs(self):
        class OtherConnection(sqlite3.Connection):
            pass

        db = init_db(self.url, engine_args={"connect_args": {"factory": OtherConnection}})
        self.assertIsInstance(TestConnectArgs.driver_connection(db), OtherConnection)
        close_db()
        db = init_db(self.url, engine_args={"connect_args": {"factory": OtherConnection}},
                     factory=CustomConnection)   # kwargs l'emporte
        self.assertIsInstance(TestConnectArgs.driver_connection(db), CustomConnection)

    def test_memory_sqlite_with_engine_args(self):
        engine_args = {"execution_options": {"app": "test"}, "connect_args": {"factory": CustomConnection}}
        db = init_db("sqlite://", engine_args=engine_args)
        self.assertEqual(db.engine.get_execution_options()["app"], "test")
        self.assertIsInstance(TestConnectArgs.driver_connection(db), CustomConnection)
        self.assertIn("connect_args", engine_args)   # le dict de l'appelant n'est pas modifie
        execute("CREATE TABLE t (x INTEGER)")
        result = []
        thread = threading.Thread(target=lambda: result.append(fetch_all("SELECT x FROM t")))
        thread.start()
        thread.join()
        self.assertEqual(result, [[]])   # check_same_thread=False conserve


@unittest.skipUnless(HAS_SQLALCHEMY, "SQLAlchemy n'est pas installe (pip install pratical[db])")
class TestCheckFailure(unittest.TestCase):
    def setUp(self):
        close_db()

    def tearDown(self):
        close_db()

    def test_check_fails_on_unreachable_database(self):
        db = init_db("sqlite:////nonexistent_dir_for_pratical_tests/test.db")
        with self.assertRaises(Exception):
            db.check()


if __name__ == "__main__":
    unittest.main()
