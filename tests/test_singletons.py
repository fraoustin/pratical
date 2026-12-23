"""
Tests unitaires pour pratical/singletons.py
"""
import abc
import threading
import time
import unittest

import pratical
from pratical import Singleton, singleton
from pratical import singletons
from pratical.singletons import _SingletonMeta


class TestSingletonBaseClass(unittest.TestCase):

    def test_same_instance(self):
        class Settings(Singleton):
            def __init__(self, value=1):
                self.value = value

        a = Settings(5)
        b = Settings(9)        # les arguments des appels suivants sont ignorés
        self.assertIs(a, b)
        self.assertEqual(b.value, 5)
        self.assertIsInstance(a, Settings)
        self.assertIsInstance(Settings, _SingletonMeta)

    def test_init_called_once(self):
        calls = []

        class Counter(Singleton):
            def __init__(self):
                calls.append(1)

        Counter()
        Counter()
        self.assertEqual(len(calls), 1)

    def test_subclasses_have_their_own_instance(self):
        class Parent(Singleton):
            pass

        class Child(Parent):
            pass

        self.assertIsNot(Parent(), Child())
        self.assertIs(Child(), Child())
        self.assertIs(Parent(), Parent())

    def test_get_and_reset_instance(self):
        class Settings(Singleton):
            pass

        self.assertIsNone(Settings.get_instance())   # ne crée pas l'instance
        a = Settings()
        self.assertIs(Settings.get_instance(), a)
        self.assertIs(Settings.reset_instance(), a)
        self.assertIsNone(Settings.get_instance())
        self.assertIsNot(Settings(), a)

    def test_failed_init_creates_nothing(self):
        class Fragile(Singleton):
            def __init__(self, ok):
                if not ok:
                    raise ValueError("boom")

        with self.assertRaises(ValueError):
            Fragile(False)
        self.assertIsNone(Fragile.get_instance())
        self.assertIs(Fragile(True), Fragile(False))

    def test_singleton_created_inside_another(self):
        """Le verrou est réentrant : pas d'interblocage."""
        class Inner(Singleton):
            pass

        class Outer(Singleton):
            def __init__(self):
                self.inner = Inner()

        self.assertIs(Outer().inner, Inner())

    def test_thread_safe(self):
        class Slow(Singleton):
            def __init__(self):
                time.sleep(0.01)

        results = []
        threads = [threading.Thread(target=lambda: results.append(Slow())) for _ in range(10)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len({id(r) for r in results}), 1)


class TestSingletonDecorator(unittest.TestCase):

    def test_example_of_readme(self):
        @singleton
        class MyClass:
            pass

        a = MyClass()
        b = MyClass()
        self.assertIs(a, b)

    def test_still_a_class(self):
        @singleton
        class Service:
            """Doc of Service."""
            kind = "service"

            def __init__(self, name="x"):
                self.name = name

            @classmethod
            def build(cls):
                return cls("built")

        self.assertIsInstance(Service, type)
        self.assertEqual(Service.__name__, "Service")
        self.assertEqual(Service.__doc__, "Doc of Service.")
        self.assertEqual(Service.__module__, __name__)
        self.assertIn("Service", Service.__qualname__)
        self.assertEqual(Service.kind, "service")
        instance = Service.build()
        self.assertIs(instance, Service())
        self.assertEqual(instance.name, "built")
        self.assertIsInstance(instance, Service)
        self.assertIsInstance(instance, Service.__wrapped__)
        self.assertIs(Service.get_instance(), instance)

    def test_super_works(self):
        class Base:
            def __init__(self):
                self.base = True

        @singleton
        class Child(Base):
            def __init__(self):
                super().__init__()
                self.child = True

        obj = Child()
        self.assertTrue(obj.base and obj.child)

    def test_subclass_of_decorated_class(self):
        @singleton
        class Parent:
            pass

        class Child(Parent):
            pass

        self.assertIs(Child(), Child())
        self.assertIsNot(Child(), Parent())

    def test_class_with_another_metaclass(self):
        @singleton
        class Plugin(abc.ABC):
            @abc.abstractmethod
            def run(self):
                ...

        with self.assertRaises(TypeError):   # toujours abstraite
            Plugin()

        @singleton
        class Concrete(abc.ABC):
            def run(self):
                return 1

        self.assertIs(Concrete(), Concrete())
        self.assertTrue(issubclass(type(Concrete), abc.ABCMeta))
        self.assertTrue(issubclass(type(Concrete), _SingletonMeta))

    def test_combined_metaclass_is_reused(self):
        @singleton
        class A(abc.ABC):
            pass

        @singleton
        class B(abc.ABC):
            pass

        self.assertIs(type(A), type(B))

    def test_slots_are_kept(self):
        @singleton
        class Slotted:
            __slots__ = ("value",)

        obj = Slotted()
        with self.assertRaises(AttributeError):
            obj.other = 1

    def test_already_singleton_is_unchanged(self):
        class Settings(Singleton):
            pass

        self.assertIs(singleton(Settings), Settings)

    def test_not_a_class(self):
        with self.assertRaises(TypeError):
            singleton(lambda: None)


class TestCompatibility(unittest.TestCase):

    def test_module_exports(self):
        self.assertEqual(set(singletons.__all__), {"Singleton", "singleton"})

    def test_metaclass_is_private(self):
        self.assertFalse(hasattr(pratical, "SingletonMeta"))
        self.assertFalse(hasattr(singletons, "SingletonMeta"))


if __name__ == "__main__":
    unittest.main()
