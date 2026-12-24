"""
Tests unitaires pour pratical/dburl.py.

Les URL sont lues sans base ; les pools utilisent sqlite3 dans un dossier temporaire, ou de faux
pilotes DB-API injectes dans sys.modules a la place de pymysql, psycopg, oracledb : aucun reseau.
"""
import os
import sqlite3
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

import pratical
from pratical import dburl
from pratical.dbpool import DBPool, close_db, get_db, init_db
from pratical.dburl import BACKENDS, init_db_url, mask_url, parse_db_url, server_version

SECRET = "p@ss:w/rd"
ENCODED = "p%40ss%3Aw%2Frd"


class FakeCursor:
    """Curseur qui renvoie toujours `version` et note les requetes executees."""

    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=None):
        self.conn.executed.append(sql)

    def fetchone(self):
        return (self.conn.version,)

    def fetchall(self):
        return [(1,)]

    def close(self):
        pass


class FakeConnection:
    """Connexion DB-API minimale ; `version` est ce que renvoie le serveur."""

    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        self.executed = []
        self.version = "11.8.3-MariaDB-ubu2404"

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


def fake_driver():
    """Faux module DB-API : connect() cree une FakeConnection, gardee dans `created`."""
    created = []

    def connect(*args, **kwargs):
        created.append(FakeConnection(*args, **kwargs))
        return created[-1]

    return SimpleNamespace(connect=connect, paramstyle="pyformat", created=created)


class TestParse(unittest.TestCase):
    def test_mysql(self):
        url = parse_db_url(f"mysql+pymysql://app:{ENCODED}@db.local:3307/shop?charset=utf8mb4&connect_timeout=10")
        self.assertIs(url.backend, BACKENDS["mysql"])
        self.assertEqual(url.name, "shop")
        self.assertIsNone(url.database)
        self.assertEqual(url.kwargs, {"host": "db.local", "port": 3307, "user": "app", "password": SECRET,
                                      "database": "shop", "charset": "utf8mb4", "connect_timeout": 10})

    def test_mysql_aliases_and_defaults(self):
        for scheme in ("mysql", "mariadb", "mariadb+pymysql", "MySQL"):
            url = parse_db_url(f"{scheme}://app@db/shop")
            self.assertIs(url.backend, BACKENDS["mysql"])
            self.assertEqual(url.kwargs, {"host": "db", "user": "app", "database": "shop"})

    def test_postgresql(self):
        for scheme in ("postgresql", "postgres", "postgresql+psycopg"):
            url = parse_db_url(f"{scheme}://app:{ENCODED}@db:5432/shop?sslmode=require")
            self.assertIs(url.backend, BACKENDS["postgresql"])
            self.assertEqual(url.kwargs, {"host": "db", "port": 5432, "user": "app", "password": SECRET,
                                          "dbname": "shop", "sslmode": "require"})

    def test_oracle(self):
        url = parse_db_url(f"oracle+oracledb://app:{ENCODED}@db:1522/?service_name=XEPDB1")
        self.assertIs(url.backend, BACKENDS["oracle"])
        self.assertEqual(url.name, "XEPDB1")
        self.assertEqual(url.kwargs, {"user": "app", "password": SECRET, "dsn": "db:1522/XEPDB1"})
        self.assertEqual(parse_db_url("oracle://app:x@db/ORCL").kwargs["dsn"], "db:1521/ORCL")

    def test_mssql(self):
        url = parse_db_url(f"mssql+pyodbc://app:{ENCODED}@db:1433/shop?driver=ODBC+Driver+17+for+SQL+Server"
                           "&TrustServerCertificate=yes")
        self.assertIs(url.backend, BACKENDS["mssql"])
        self.assertEqual(url.database, "DRIVER={ODBC Driver 17 for SQL Server};SERVER=db,1433;DATABASE=shop;"
                                       f"UID=app;PWD={SECRET};TrustServerCertificate=yes")
        self.assertEqual(url.kwargs, {})
        self.assertIn("DRIVER={ODBC Driver 18 for SQL Server};SERVER=db;", parse_db_url("mssql://app:x@db/shop").database)

    def test_sqlite(self):
        self.assertEqual(parse_db_url("sqlite:////data/base.db").database, "/data/base.db")
        self.assertEqual(parse_db_url("sqlite:///data/base.db").database, "data/base.db")
        self.assertEqual(parse_db_url("sqlite:////data/base.db").name, "base.db")
        self.assertEqual(parse_db_url("sqlite://").database, ":memory:")
        self.assertEqual(parse_db_url("sqlite:///base.db?timeout=10").kwargs, {"timeout": 10})

    def test_unsupported_scheme(self):
        with self.assertRaises(ValueError) as ctx:
            parse_db_url(f"nope://app:{ENCODED}@db/shop")
        self.assertIn("nope", str(ctx.exception))
        self.assertNotIn(ENCODED, str(ctx.exception))

    def test_invalid_port(self):
        with self.assertRaises(ValueError) as ctx:
            parse_db_url(f"mysql://app:{ENCODED}@db:abc/shop")
        self.assertNotIn(ENCODED, str(ctx.exception))
        self.assertNotIn(SECRET, str(ctx.exception))

    def test_repr_hides_the_password(self):
        for url in (f"mysql://app:{ENCODED}@db/shop", f"mssql://app:{ENCODED}@db/shop"):
            text = repr(parse_db_url(url))
            self.assertNotIn(SECRET, text)
            self.assertIn("name='shop'", text)


class TestMaskUrl(unittest.TestCase):
    def test_password_is_hidden(self):
        self.assertEqual(mask_url(f"mysql+pymysql://app:{ENCODED}@db:3306/shop?charset=utf8mb4"),
                         "mysql+pymysql://app:***@db:3306/shop?charset=utf8mb4")

    def test_unencoded_at_in_password(self):
        self.assertEqual(mask_url("postgresql://app:a@b@db/shop"), "postgresql://app:***@db/shop")

    def test_url_without_password_is_unchanged(self):
        for url in ("sqlite:////data/base.db", "mysql://app@db/shop", "postgresql://db/shop"):
            self.assertEqual(mask_url(url), url)


class TestInitDbUrl(unittest.TestCase):
    def setUp(self):
        close_db()
        self.addCleanup(close_db)
        self.driver = fake_driver()
        patcher = mock.patch.dict("sys.modules", {"pymysql": self.driver, "oracledb": self.driver})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_driver_receives_the_arguments_of_the_url(self):
        db = init_db_url(f"mysql://app:{ENCODED}@db/shop?charset=utf8mb4", pool_size=2)
        self.assertEqual(len(self.driver.created), 2)
        self.assertEqual(self.driver.created[0].args, ())
        self.assertEqual(self.driver.created[0].kwargs, {"host": "db", "user": "app", "password": SECRET,
                                                         "database": "shop", "charset": "utf8mb4"})
        self.assertIs(db.backend, BACKENDS["mysql"])
        self.assertIs(get_db(), db)

    def test_kwargs_override_the_url(self):
        init_db_url("mysql://app:x@db/shop?charset=latin1", pool_size=1, charset="utf8mb4", ssl={"ca": "ca.pem"})
        self.assertEqual(self.driver.created[0].kwargs["charset"], "utf8mb4")
        self.assertEqual(self.driver.created[0].kwargs["ssl"], {"ca": "ca.pem"})

    def test_ping_of_the_backend_by_default(self):
        self.assertEqual(init_db_url("mysql://app:x@db/shop", pool_size=1).ping, "SELECT 1")
        close_db()
        self.assertEqual(init_db_url("oracle://app:x@db/XE", pool_size=1).ping, "SELECT 1 FROM DUAL")

    def test_ping_can_be_changed_or_disabled(self):
        self.assertEqual(init_db_url("mysql://app:x@db/shop", pool_size=1, ping="DO 1").ping, "DO 1")
        for ping in (False, None):
            close_db()
            self.assertIsNone(init_db_url("mysql://app:x@db/shop", pool_size=1, ping=ping).ping)

    def test_pool_options_are_passed(self):
        db = init_db_url("mysql://app:x@db/shop", pool_size=3, timeout=7, recycle=None, lazy=True)
        self.assertEqual((db.pool_size, db.timeout, db.recycle), (3, 7, None))
        self.assertEqual(self.driver.created, [])   # lazy

    def test_second_call_returns_the_first_pool(self):
        db = init_db_url("mysql://app:x@db/shop", pool_size=1)
        self.assertIs(init_db_url("oracle://app:x@db/XE"), db)
        self.assertIs(db.backend, BACKENDS["mysql"])

    def test_missing_driver(self):
        with mock.patch.dict("sys.modules", {"psycopg": None}):
            with self.assertRaises(ImportError) as ctx:
                init_db_url(f"postgresql://app:{ENCODED}@db/shop")
        self.assertIn("pip install 'psycopg[binary]'", str(ctx.exception))
        self.assertNotIn(ENCODED, str(ctx.exception))
        self.assertIsNone(DBPool.get_instance())

    def test_invalid_url(self):
        with self.assertRaises(ValueError):
            init_db_url("nope://db/shop")
        self.assertIsNone(DBPool.get_instance())

    def test_sqlite_file(self):
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        path = os.path.join(tmpdir.name, "url.db")
        db = init_db_url(f"sqlite:///{path}", pool_size=2, sqlite_wal=False)
        self.assertIs(db.backend, BACKENDS["sqlite"])
        self.assertIsNone(db.ping)   # no server: nothing to check
        with db.connection() as conn:
            conn.execute("CREATE TABLE t (x INTEGER)")
            self.assertEqual(conn.execute("PRAGMA journal_mode").fetchone()[0], "delete")
        self.assertTrue(os.path.exists(path))

    def test_sqlite_memory(self):
        db = init_db_url("sqlite://")
        self.assertEqual(db.pool_size, 1)


class TestServerVersion(unittest.TestCase):
    def setUp(self):
        close_db()
        self.addCleanup(close_db)
        self.driver = fake_driver()
        patcher = mock.patch.dict("sys.modules", {"pymysql": self.driver, "psycopg": self.driver,
                                                  "oracledb": self.driver})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_mariadb(self):
        init_db_url("mysql://app:x@db/shop", pool_size=1)
        self.assertEqual(server_version(), "MariaDB 11.8")
        self.assertIn("SELECT VERSION()", self.driver.created[0].executed)

    def test_mysql_and_postgresql(self):
        init_db_url("mysql://app:x@db/shop", pool_size=1)
        conn = self.driver.created[0]
        conn.version = "8.0.36"
        self.assertEqual(server_version(conn), "MySQL 8.0")
        close_db()
        init_db_url("postgresql://app:x@db/shop", pool_size=1)
        conn = self.driver.created[-1]
        conn.version = "17.2 (Debian 17.2-1.pgdg120+1)"
        self.assertEqual(server_version(conn), "PostgreSQL 17.2")
        self.assertIn("SHOW server_version", conn.executed)

    def test_oracle_reads_the_connection(self):
        init_db_url("oracle://app:x@db/XE", pool_size=1)
        conn = self.driver.created[0]
        conn.version = "23.4.0.24.05"
        self.assertEqual(server_version(conn), "Oracle 23.4")
        self.assertEqual(conn.executed, [])

    def test_version_without_numbers(self):
        init_db_url("mysql://app:x@db/shop", pool_size=1)
        conn = self.driver.created[0]
        conn.version = "unknown"
        self.assertEqual(server_version(conn), "MySQL")

    def test_sqlite(self):
        init_db_url("sqlite://")
        self.assertEqual(server_version(), "SQLite " + ".".join(sqlite3.sqlite_version.split(".")[:2]))

    def test_pool_without_backend(self):
        init_db(":memory:")
        with self.assertRaises(RuntimeError):
            server_version()


class TestExports(unittest.TestCase):
    def test_package_exposes_dburl_names(self):
        for name in ("DBUrl", "Backend", "BACKENDS", "init_db_url", "mask_url", "parse_db_url", "server_version"):
            self.assertIn(name, pratical.__all__)
            self.assertIs(getattr(pratical, name), getattr(dburl, name))

    def test_no_sqlalchemy(self):
        with open(dburl.__file__, encoding="utf-8") as f:
            self.assertNotIn("import sqlalchemy", f.read().lower())


if __name__ == "__main__":
    unittest.main()
