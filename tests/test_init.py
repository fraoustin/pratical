"""
Tests unitaires pour pratical/__init__.py
"""
import sys
import types
import inspect
import unittest

from pratical import (
    DictAsClass,
    decorate_all_methods,
    decorate_module_functions,
    decorate_module_classes,
    add_decorator,
    __version__,
)


class TestVersion(unittest.TestCase):
    def test_version_is_defined(self):
        self.assertEqual(__version__, "0.3.0")


class TestDictAsClassBasics(unittest.TestCase):
    def test_construction_with_kwargs(self):
        d = DictAsClass(a=1, b="two")
        self.assertEqual(d["a"], 1)
        self.assertEqual(d["b"], "two")
        self.assertIsInstance(d, dict)

    def test_attribute_read_access(self):
        d = DictAsClass(a=1)
        self.assertEqual(d.a, 1)

    def test_attribute_write_access(self):
        d = DictAsClass(a=1)
        d.b = 2
        self.assertEqual(d["b"], 2)
        self.assertEqual(d.b, 2)

    def test_attribute_write_updates_dict_view(self):
        d = DictAsClass()
        d.x = 10
        self.assertIn("x", d)
        self.assertEqual(dict(d), {"x": 10})

    def test_missing_attribute_raises_attribute_error(self):
        d = DictAsClass(a=1)
        with self.assertRaises(AttributeError):
            _ = d.missing

    def test_delattr_removes_key(self):
        d = DictAsClass(a=1)
        del d.a
        self.assertNotIn("a", d)

    def test_delattr_missing_raises_attribute_error(self):
        d = DictAsClass()
        with self.assertRaises(AttributeError):
            del d.missing

    def test_setitem_also_available_as_attribute(self):
        d = DictAsClass()
        d["y"] = 5
        self.assertEqual(d.y, 5)


class TestDictAsClassFromDict(unittest.TestCase):
    def test_from_dict_with_flat_dict(self):
        d = DictAsClass.from_dict({"a": 1, "b": 2})
        self.assertIsInstance(d, DictAsClass)
        self.assertEqual(d.a, 1)
        self.assertEqual(d.b, 2)

    def test_from_dict_rejects_non_dict(self):
        with self.assertRaises(TypeError):
            DictAsClass.from_dict([1, 2, 3])

    def test_from_dict_rejects_non_dict_error_message(self):
        with self.assertRaises(TypeError) as ctx:
            DictAsClass.from_dict("not a dict")
        self.assertIn("str", str(ctx.exception))

    def test_from_dict_wraps_nested_dict(self):
        """_wrap() utilise desormais DictAsClass(**value) : un dict imbrique
        (pas encore un DictAsClass) est correctement transforme recursivement.
        """
        d = DictAsClass.from_dict({"a": 1, "b": {"c": 2}})
        self.assertIsInstance(d.b, DictAsClass)
        self.assertEqual(d.b.c, 2)

    def test_constructor_wraps_nested_dict(self):
        """Meme verification, declenchee directement via le constructeur
        avec un dict imbrique passe en kwarg.
        """
        d = DictAsClass(a=1, b={"c": 2})
        self.assertIsInstance(d.b, DictAsClass)
        self.assertEqual(d.b.c, 2)

    def test_wraps_dict_nested_in_list(self):
        """_wrap() est recursif sur les listes : chaque dict d'une liste doit
        aussi devenir un DictAsClass.

        Note : on evite volontairement le nom de cle `items`, qui entre en
        collision avec la methode `dict.items()` deja presente sur la classe
        (l'acces `d.items` renvoie alors la methode, pas la valeur stockee,
        car `__getattr__` n'est appele qu'en dernier recours).
        """
        d = DictAsClass(records=[{"y": 1}, {"y": 2}])
        self.assertIsInstance(d.records[0], DictAsClass)
        self.assertEqual(d.records[0].y, 1)
        self.assertEqual(d.records[1].y, 2)


class TestDictAsClassToDict(unittest.TestCase):
    def test_to_dict_returns_plain_nested_dict(self):
        """to_dict() reference desormais bien DictAsClass (au lieu de l'ancien
        `AttrDict` inexistant) : la conversion recursive fonctionne.
        """
        inner = DictAsClass(c=2)
        d = DictAsClass(a=1, b=inner)
        self.assertEqual(d.to_dict(), {"a": 1, "b": {"c": 2}})

    def test_to_dict_unwraps_nested_dict_built_from_plain_dict(self):
        d = DictAsClass(a=1, b={"c": 2, "d": {"e": 3}})
        self.assertEqual(d.to_dict(), {"a": 1, "b": {"c": 2, "d": {"e": 3}}})

    def test_to_dict_unwraps_list_of_dicts(self):
        d = DictAsClass(records=[{"y": 1}, {"y": 2}])
        self.assertEqual(d.to_dict(), {"records": [{"y": 1}, {"y": 2}]})

    def test_to_dict_result_is_plain_dict_not_DictAsClass(self):
        d = DictAsClass(a=1, b={"c": 2})
        result = d.to_dict()
        self.assertNotIsInstance(result, DictAsClass)
        self.assertNotIsInstance(result["b"], DictAsClass)


class TestDecorateAllMethods(unittest.TestCase):
    def test_wraps_every_public_method(self):
        calls = []

        def tracker(func):
            def wrapper(*args, **kwargs):
                calls.append(func.__name__)
                return func(*args, **kwargs)
            return wrapper

        class Foo:
            def bar(self):
                return 42

            def baz(self, x):
                return x + 1

        decorate_all_methods(tracker)(Foo)
        instance = Foo()

        self.assertEqual(instance.bar(), 42)
        self.assertEqual(instance.baz(1), 2)
        self.assertEqual(calls, ["bar", "baz"])

    def test_dunder_methods_are_not_wrapped(self):
        calls = []

        def tracker(func):
            def wrapper(*args, **kwargs):
                calls.append(func.__name__)
                return func(*args, **kwargs)
            return wrapper

        class Foo:
            def __init__(self):
                self.value = 1

            def bar(self):
                return self.value

        decorate_all_methods(tracker)(Foo)
        instance = Foo()  # __init__ ne doit pas etre trace
        instance.bar()

        self.assertEqual(calls, ["bar"])


class TestDecorateModuleFunctions(unittest.TestCase):
    def _make_fake_module(self, name):
        mod = types.ModuleType(name)
        exec(
            "def foo(x):\n"
            "    return x * 2\n"
            "def excluded(x):\n"
            "    return x\n",
            mod.__dict__,
        )
        sys.modules[name] = mod
        self.addCleanup(sys.modules.pop, name, None)
        return mod

    def test_decorates_functions_of_named_module(self):
        mod = self._make_fake_module("fake_module_for_functions")
        calls = []

        def tracker(func):
            def wrapper(*args, **kwargs):
                calls.append(func.__name__)
                return func(*args, **kwargs)
            return wrapper

        decorate_module_functions(mod.__name__, tracker)

        self.assertEqual(mod.foo(3), 6)
        self.assertEqual(mod.excluded(5), 5)
        self.assertEqual(calls, ["foo", "excluded"])

    def test_exclude_parameter_skips_listed_functions(self):
        mod = self._make_fake_module("fake_module_for_exclude")
        calls = []

        def tracker(func):
            def wrapper(*args, **kwargs):
                calls.append(func.__name__)
                return func(*args, **kwargs)
            return wrapper

        decorate_module_functions(mod.__name__, tracker, exclude=("excluded",))

        mod.foo(1)
        mod.excluded(1)

        self.assertEqual(calls, ["foo"])


class TestDecorateModuleClasses(unittest.TestCase):
    def test_decorates_classes_of_named_module(self):
        mod_name = "fake_module_for_classes"
        mod = types.ModuleType(mod_name)
        exec(
            "class A:\n"
            "    def m(self):\n"
            "        return 1\n",
            mod.__dict__,
        )
        sys.modules[mod_name] = mod
        self.addCleanup(sys.modules.pop, mod_name, None)

        calls = []

        def tracker(func):
            def wrapper(*args, **kwargs):
                calls.append(func.__name__)
                return func(*args, **kwargs)
            return wrapper

        decorate_module_classes(mod_name, tracker)

        instance = mod.A()
        self.assertEqual(instance.m(), 1)
        self.assertEqual(calls, ["m"])


class TestAddDecorator(unittest.TestCase):
    def test_add_decorator_on_plain_function(self):
        def tracker(func):
            def wrapper(*args, **kwargs):
                return ("wrapped", func(*args, **kwargs))
            return wrapper

        def standalone(x):
            return x + 1

        # standalone est defini dans ce module de test : add_decorator va
        # remplacer l'attribut du module courant par la version decoree.
        result = add_decorator(standalone, tracker)
        self.assertTrue(result)

        module = sys.modules[standalone.__module__]
        self.assertEqual(module.standalone(1), ("wrapped", 2))

    def test_add_decorator_on_bound_method(self):
        def tracker(func):
            def wrapper(*args, **kwargs):
                return ("wrapped", func(*args, **kwargs))
            return wrapper

        class Foo:
            def bar(self, x):
                return x + 1

        instance = Foo()
        result = add_decorator(instance.bar, tracker)

        self.assertTrue(result)
        self.assertEqual(instance.bar(10), ("wrapped", 11))

    def test_add_decorator_on_class(self):
        """add_decorator utilise desormais `obj` (au lieu de l'ancien
        `subobj` inexistant) : decorer une classe fonctionne correctement.
        """
        def tracker(func):
            def wrapper(*args, **kwargs):
                return func(*args, **kwargs)
            return wrapper

        class Foo:
            def bar(self):
                return 1

        add_decorator(Foo, tracker)
        self.assertEqual(Foo().bar(), 1)

    def test_add_decorator_on_module(self):
        """add_decorator utilise desormais `obj.__name__` (au lieu de l'objet
        module lui-meme) lors de l'appel a decorate_module_functions /
        decorate_module_classes : decorer un module fonctionne correctement.
        """
        def tracker(func):
            def wrapper(*args, **kwargs):
                return func(*args, **kwargs)
            return wrapper

        mod_name = "fake_module_for_add_decorator"
        mod = types.ModuleType(mod_name)
        exec("def foo(x):\n    return x * 2\n", mod.__dict__)
        sys.modules[mod_name] = mod
        self.addCleanup(sys.modules.pop, mod_name, None)

        add_decorator(mod, tracker)
        self.assertEqual(mod.foo(2), 4)

    def test_add_decorator_on_module_name(self):
        """Un nom de module (str) est accepte, comme add_decorator('requests.api', ...)."""
        calls = []

        def tracker(func):
            def wrapper(*args, **kwargs):
                calls.append(func.__name__)
                return func(*args, **kwargs)
            return wrapper

        mod_name = "fake_module_for_add_decorator_str"
        mod = types.ModuleType(mod_name)
        exec("def foo(x):\n    return x * 2\n", mod.__dict__)
        sys.modules[mod_name] = mod
        self.addCleanup(sys.modules.pop, mod_name, None)

        self.assertTrue(add_decorator(mod_name, tracker))
        self.assertEqual(mod.foo(2), 4)
        self.assertEqual(calls, ["foo"])

    def test_add_decorator_on_unknown_module_name_raises(self):
        with self.assertRaises(ModuleNotFoundError):
            add_decorator("no_such_module_for_pratical_tests", lambda f: f)

    def test_add_decorator_on_classmethod_keeps_it_a_classmethod(self):
        def tracker(func):
            def wrapper(*args, **kwargs):
                return ("wrapped", func(*args, **kwargs))
            return wrapper

        class Foo:
            @classmethod
            def name(cls):
                return cls.__name__

        self.assertTrue(add_decorator(Foo.name, tracker))
        self.assertEqual(Foo.name(), ("wrapped", "Foo"))
        self.assertEqual(Foo().name(), ("wrapped", "Foo"))

    def test_add_decorator_on_unsupported_object_returns_false(self):
        self.assertFalse(add_decorator(42, lambda f: f))


class TestDictAsClassExtra(unittest.TestCase):
    def test_from_dict_accepts_non_string_keys(self):
        d = DictAsClass.from_dict({1: "one", "a": {2: "two"}})
        self.assertEqual(d[1], "one")
        self.assertEqual(d.a[2], "two")

    def test_from_dict_on_subclass_returns_subclass(self):
        class Config(DictAsClass):
            pass

        self.assertIsInstance(Config.from_dict({"a": 1}), Config)

    def test_attribute_assignment_wraps_dict(self):
        d = DictAsClass()
        d.sub = {"x": 1}
        self.assertIsInstance(d.sub, DictAsClass)
        self.assertEqual(d.sub.x, 1)

    def test_missing_attribute_error_message(self):
        with self.assertRaises(AttributeError) as ctx:
            _ = DictAsClass().missing
        self.assertIn("missing", str(ctx.exception))

    def test_original_dict_is_not_modified(self):
        source = {"a": {"b": 1}}
        DictAsClass.from_dict(source)
        self.assertIs(type(source["a"]), dict)


class TestPackage(unittest.TestCase):
    def test_import_installs_logging_levels(self):
        import logging
        import pratical  # noqa: F401
        self.assertTrue(callable(logging.analyze))
        self.assertTrue(callable(logging.metric))
        self.assertTrue(callable(logging.audit))
        self.assertTrue(callable(logging.security))

    def test_logging_helpers_are_exported(self):
        import pratical
        from pratical import logs
        self.assertIs(pratical.setup_logging, logs.setup_logging)
        self.assertIs(pratical.mask, logs.mask)
        self.assertIs(pratical.clean_log, logs.clean_log)

    def test_unknown_attribute_raises_attribute_error(self):
        import pratical
        with self.assertRaises(AttributeError):
            _ = pratical.does_not_exist

    def test_star_import_does_not_need_optional_extras(self):
        import pratical
        for name in pratical.__all__:
            self.assertTrue(hasattr(pratical, name), name)
        self.assertNotIn("build_app", pratical.__all__)   # pratical.mcp needs the extra [mcp]

    def test_dbpool_names_are_exported(self):
        import pratical
        from pratical import dbpool
        for name in ("DBPool", "init_db", "get_db", "close_db"):
            self.assertIn(name, pratical.__all__)
            self.assertIs(getattr(pratical, name), getattr(dbpool, name))


if __name__ == "__main__":
    unittest.main()
