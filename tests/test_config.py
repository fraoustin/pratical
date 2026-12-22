"""
Tests unitaires pour pratical/config.py
"""
import configparser
import io
import os
import tempfile
import unittest

from pratical import ConfigParser, InheritanceError, cast_value
from pratical.config import ConfigParser as ConfigParserFromModule


class TestConfigParserHeritage(unittest.TestCase):

    def setUp(self):
        # Configuration de test en mémoire
        self.cfg = ConfigParser()
        self.cfg.read_dict({
            "DEFAULT": {
                "keydefault": "fromdefault",
            },
            "base": {
                "host": "localhost",
                "port": "8080",
                "debug": "false",
            },
            "dev": {
                "from": "base",
                "debug": "true",
            },
            "prod": {
                "from": "base",
                "keydefault": "fromprod",
            },
            "staging": {
                "from": "dev",
            },
            "prod2": {
                "from": "prod",
            },
        })

    # --- Tests basiques ---

    def test_exported_by_package(self):
        self.assertIs(ConfigParser, ConfigParserFromModule)
        self.assertTrue(issubclass(ConfigParser, configparser.ConfigParser))

    def test_direct_value(self):
        """Une valeur définie directement doit être lue normalement."""
        self.assertEqual(self.cfg.get("base", "host"), "localhost")

    def test_inherited_value(self):
        """Une section enfant doit hériter des valeurs."""
        self.assertEqual(self.cfg.get("dev", "host"), "localhost")
        self.assertEqual(self.cfg.get("prod", "port"), "8080")

    def test_override_value(self):
        """Une valeur redéfinie ne doit pas utiliser celle du parent."""
        self.assertEqual(self.cfg.get("dev", "debug"), "true")
        self.assertEqual(self.cfg.get("base", "debug"), "false")

    def test_option_name_is_case_insensitive(self):
        self.assertEqual(self.cfg.get("dev", "HOST"), "localhost")

    def test_missing_option_with_fallback(self):
        """Le fallback doit être retourné si l'option n'existe pas."""
        self.assertEqual(self.cfg.get("dev", "unknown", fallback="DEFAULT"), "DEFAULT")
        self.assertIsNone(self.cfg.get("dev", "unknown", fallback=None))

    def test_missing_option_error(self):
        """Sans fallback, une erreur doit être levée."""
        with self.assertRaises(configparser.NoOptionError):
            self.cfg.get("dev", "unknown")

    def test_missing_section(self):
        with self.assertRaises(configparser.NoSectionError):
            self.cfg.get("unknown", "host")
        self.assertEqual(self.cfg.get("unknown", "host", fallback="x"), "x")

    def test_vars_have_priority(self):
        self.assertEqual(self.cfg.get("dev", "host", vars={"host": "example.org"}), "example.org")

    def test_from_option_is_readable(self):
        self.assertEqual(self.cfg.get("dev", "from"), "base")
        self.assertEqual(self.cfg.get("staging", "from"), "dev")

    def test_typed_getters(self):
        self.assertEqual(self.cfg.getint("staging", "port"), 8080)
        self.assertIs(self.cfg.getboolean("staging", "debug"), True)
        self.assertIs(self.cfg.getboolean("prod", "debug"), False)
        self.assertEqual(self.cfg.getint("staging", "unknown", fallback=1), 1)

    # --- Tests sur l'héritage en chaîne ---

    def test_multi_level_inheritance(self):
        self.assertEqual(self.cfg.get("staging", "host"), "localhost")
        self.assertEqual(self.cfg.get("staging", "debug"), "true")

    def test_ancestors(self):
        self.assertEqual(self.cfg.ancestors("staging"), ["dev", "base"])
        self.assertEqual(self.cfg.ancestors("base"), [])
        self.assertEqual(self.cfg.ancestors("DEFAULT"), [])
        with self.assertRaises(configparser.NoSectionError):
            self.cfg.ancestors("unknown")

    def test_parent_change_is_seen(self):
        self.cfg.set("base", "host", "db.local")
        self.assertEqual(self.cfg.get("staging", "host"), "db.local")

    # --- Tests sur les erreurs d'héritage ---

    def test_missing_parent(self):
        self.cfg.read_dict({"broken": {"from": "nothing"}})
        with self.assertRaisesRegex(InheritanceError, "nothing"):
            self.cfg.get("broken", "host")
        with self.assertRaises(InheritanceError):   # pas masquée par le fallback
            self.cfg.get("broken", "host", fallback="x")

    def test_self_inheritance(self):
        self.cfg.read_dict({"loop": {"from": "loop"}})
        with self.assertRaisesRegex(InheritanceError, "loop -> loop"):
            self.cfg.get("loop", "host")

    def test_inheritance_cycle(self):
        self.cfg.read_dict({"a": {"from": "b"}, "b": {"from": "c"}, "c": {"from": "a"}})
        with self.assertRaisesRegex(InheritanceError, "a -> b -> c -> a"):
            self.cfg.get("a", "host")
        self.assertIsInstance(InheritanceError("x"), configparser.Error)

    def test_empty_from_or_default_means_no_parent(self):
        self.cfg.read_dict({"empty": {"from": ""}, "dflt": {"from": "DEFAULT"}})
        self.assertEqual(self.cfg.ancestors("empty"), [])
        self.assertEqual(self.cfg.ancestors("dflt"), [])
        self.assertEqual(self.cfg.get("dflt", "keydefault"), "fromdefault")

    def test_from_in_default_is_ignored(self):
        self.cfg.set("DEFAULT", "from", "base")
        self.assertEqual(self.cfg.ancestors("base"), [])
        self.assertFalse(self.cfg.has_option("prod2", "unknown"))

    def test_custom_inherited_name(self):
        cfg = ConfigParser(inherited="extends")
        cfg.read_dict({"base": {"host": "localhost"}, "dev": {"extends": "base", "from": "nothing"}})
        self.assertEqual(cfg.inherited, "extends")
        self.assertEqual(cfg.get("dev", "host"), "localhost")

    def test_positional_arguments_of_configparser(self):
        cfg = ConfigParser({"keydefault": "x"})
        cfg.read_dict({"base": {}})
        self.assertEqual(cfg.get("base", "keydefault"), "x")

    # --- Tests items() / options() / has_option() ---

    def test_items_contains_inherited(self):
        items = dict(self.cfg["dev"].items())
        self.assertIn("host", items)
        self.assertIn("port", items)
        self.assertIn("debug", items)
        self.assertIn("keydefault", items)

    def test_parser_items(self):
        items = dict(self.cfg.items("staging"))
        self.assertEqual(items, {"from": "dev", "debug": "true", "host": "localhost", "port": "8080",
                                 "keydefault": "fromdefault"})
        self.assertEqual(dict(self.cfg.items("DEFAULT")), {"keydefault": "fromdefault"})
        self.assertEqual(dict(self.cfg.items("dev", vars={"host": "h"}))["host"], "h")
        self.assertIn("base", [name for name, _ in self.cfg.items()])
        with self.assertRaises(configparser.NoSectionError):
            self.cfg.items("unknown")

    def test_options_order(self):
        self.assertEqual(self.cfg.options("staging"), ["from", "debug", "host", "port", "keydefault"])
        with self.assertRaises(configparser.NoSectionError):
            self.cfg.options("unknown")

    def test_has_option(self):
        self.assertTrue(self.cfg.has_option("staging", "host"))
        self.assertTrue(self.cfg.has_option("staging", "keydefault"))
        self.assertTrue(self.cfg.has_option("DEFAULT", "keydefault"))
        self.assertFalse(self.cfg.has_option("staging", "unknown"))
        self.assertFalse(self.cfg.has_option("unknown", "host"))

    def test_section_proxy(self):
        section = self.cfg["staging"]
        self.assertEqual(section["host"], "localhost")
        self.assertIn("port", section)
        self.assertEqual(section.get("unknown", "x"), "x")
        self.assertEqual(section.getint("port"), 8080)
        self.assertEqual(len(section), 5)
        self.assertEqual(dict(section)["debug"], "true")
        with self.assertRaises(KeyError):
            section["unknown"]

    # --- Tests default section ---

    def test_basic_default_value(self):
        self.assertEqual(self.cfg.get("base", "keydefault"), "fromdefault")
        self.assertEqual(self.cfg.get("dev", "keydefault"), "fromdefault")
        self.assertEqual(self.cfg.get("DEFAULT", "keydefault"), "fromdefault")

    def test_advance_default_value(self):
        """Une valeur d'une section parente passe avant celle de DEFAULT."""
        self.assertEqual(self.cfg.get("prod", "keydefault"), "fromprod")
        self.assertEqual(self.cfg.get("prod2", "keydefault"), "fromprod")


class TestInterpolation(unittest.TestCase):

    def test_inherited_value_is_interpolated_in_child(self):
        cfg = ConfigParser()
        cfg.read_dict({"base": {"host": "localhost", "port": "8080", "url": "http://%(host)s:%(port)s"},
                       "dev": {"from": "base", "port": "9000"}})
        self.assertEqual(cfg.get("base", "url"), "http://localhost:8080")
        self.assertEqual(cfg.get("dev", "url"), "http://localhost:9000")
        self.assertEqual(cfg.get("dev", "url", raw=True), "http://%(host)s:%(port)s")
        self.assertEqual(dict(cfg.items("dev"))["url"], "http://localhost:9000")
        self.assertEqual(dict(cfg.items("dev", raw=True))["url"], "http://%(host)s:%(port)s")

    def test_extended_interpolation(self):
        cfg = ConfigParser(interpolation=configparser.ExtendedInterpolation())
        cfg.read_dict({"base": {"host": "localhost", "url": "http://${host}"},
                       "dev": {"from": "base", "host": "dev.local"},
                       "other": {"url": "${dev:url}/api"}})
        self.assertEqual(cfg.get("dev", "url"), "http://dev.local")
        self.assertEqual(cfg.get("other", "url"), "http://dev.local/api")

    def test_allow_no_value(self):
        cfg = ConfigParser(allow_no_value=True)
        cfg.read_string("[base]\nflag\n[dev]\nfrom = base\n")
        self.assertIsNone(cfg.get("dev", "flag"))


class TestReadWrite(unittest.TestCase):

    CONTENT = ("[DEFAULT]\nvara = default vara\n\n"
               "[modeone]\nvarb = varb\nvarc = varc from mode one\n\n"
               "[modetwo]\nfrom = modeone\nvarb = varb from modetwo\nvard = vard\n")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "config.ini")
        with open(self.path, "w", encoding="utf-8") as fh:
            fh.write(self.CONTENT)

    def test_read_file(self):
        cfg = ConfigParser()
        self.assertEqual(cfg.read(self.path, encoding="utf-8"), [self.path])
        self.assertEqual(cfg.filename, self.path)
        self.assertEqual(cfg["modetwo"]["varc"], "varc from mode one")
        self.assertEqual(cfg["modetwo"]["varb"], "varb from modetwo")
        self.assertEqual(cfg["modetwo"]["vara"], "default vara")

    def test_read_list_does_not_remember_file(self):
        cfg = ConfigParser()
        self.assertEqual(cfg.read([self.path, self.path + ".missing"], encoding="utf-8"), [self.path])
        self.assertIsNone(cfg.filename)
        with self.assertRaises(ValueError):
            cfg.write()

    def test_write_back_to_read_file(self):
        cfg = ConfigParser()
        cfg.read(self.path, encoding="utf-8")
        cfg.set("modetwo", "vard", "vard modifiée")
        cfg.write()
        other = ConfigParser()
        other.read(self.path, encoding="utf-8")
        self.assertEqual(other.get("modetwo", "vard"), "vard modifiée")
        self.assertEqual(other.get("modetwo", "from"), "modeone")   # l'héritage est réécrit tel quel
        self.assertFalse("varc" in other._sections["modetwo"])      # les valeurs héritées ne sont pas copiées

    def test_write_to_stream(self):
        cfg = ConfigParser()
        cfg.read(self.path, encoding="utf-8")
        stream = io.StringIO()
        cfg.write(stream, space_around_delimiters=False)
        self.assertIn("from=modeone", stream.getvalue())

    def test_write_without_read(self):
        with self.assertRaises(ValueError):
            ConfigParser().write()


class TestCastValue(unittest.TestCase):

    def test_bool(self):
        self.assertIs(cast_value("true"), True)
        self.assertIs(cast_value("False"), False)
        self.assertIs(cast_value(" TRUE "), True)

    def test_numbers(self):
        self.assertEqual(cast_value("42"), 42)
        self.assertIsInstance(cast_value("42"), int)
        self.assertEqual(cast_value("-7"), -7)
        self.assertEqual(cast_value("3.14"), 3.14)
        self.assertEqual(cast_value("1e3"), 1000.0)
        self.assertIsInstance(cast_value("1e3"), float)

    def test_strings_unchanged(self):
        for value in ("localhost", "1.2.3", "yes", "", "nan", "inf", "-Infinity"):
            self.assertEqual(cast_value(value), value)

    def test_non_string_unchanged(self):
        self.assertIsNone(cast_value(None))
        self.assertEqual(cast_value(5), 5)

    def test_as_converter(self):
        cfg = ConfigParser(converters={"value": cast_value})
        cfg.read_dict({"base": {"port": "8080", "debug": "true", "host": "localhost"},
                       "dev": {"from": "base"}})
        self.assertEqual(cfg.getvalue("dev", "port"), 8080)
        self.assertIs(cfg["dev"].getvalue("debug"), True)
        self.assertEqual(cfg["dev"].getvalue("host"), "localhost")
        self.assertEqual(cfg["dev"].getvalue("unknown", 0), 0)


if __name__ == "__main__":
    unittest.main()
