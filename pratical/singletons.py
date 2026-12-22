"""
Singleton classes: a single instance per class, created on the first call, thread-safe.

Two equivalent ways::

    class Settings(Singleton): ...                 # inherit from Singleton

    @singleton                                     # decorate the class (also works with ABCs...)
    class Cache: ...

The first call creates the instance; the next ones return it and their arguments are ignored
(`__init__` is not called again). Each class, subclasses included, has its own instance.
`Settings.get_instance()` returns the instance (or None) without creating it,
`Settings.reset_instance()` forgets it, so that the next call creates a new one.

Only the standard library is used: importing this module has no side effect.
"""
import functools
import threading
from typing import Any, TypeVar

__all__ = ["Singleton", "singleton"]

T = TypeVar("T", bound=type)


class _SingletonMeta(type):
    """Metaclass behind Singleton and @singleton (private): a single instance per class, thread-safe.

    The instance is stored in the `_instance` attribute of the class itself (not inherited by
    subclasses, which get their own instance).
    """

    # reentrant: the __init__ of a singleton may create another singleton
    _lock = threading.RLock()

    def __call__(cls, *args: Any, **kwargs: Any) -> Any:
        instance = cls.__dict__.get("_instance")
        if instance is None:
            with _SingletonMeta._lock:
                instance = cls.__dict__.get("_instance")
                if instance is None:
                    instance = super().__call__(*args, **kwargs)
                    cls._instance = instance
        return instance

    def get_instance(cls) -> Any:
        """Return the instance of the class, or None if it was not created yet (never creates it)."""
        return cls.__dict__.get("_instance")

    def reset_instance(cls) -> Any:
        """Forget the instance of the class, so that the next call creates a new one; return the old one (or None).

        Nothing is closed or released: do it before, if the instance holds resources.
        """
        with _SingletonMeta._lock:
            instance = cls.__dict__.get("_instance")
            cls._instance = None
            return instance


class Singleton(metaclass=_SingletonMeta):
    """Base class: `class Settings(Singleton)` makes Settings a singleton.

    For a class that already has another metaclass (ABC, Enum...), use the @singleton decorator instead.
    """

    __slots__ = ()


@functools.cache
def _singleton_metaclass(meta: type) -> type:
    """Return a metaclass combining _SingletonMeta and `meta` (the metaclass of the decorated class)."""
    if issubclass(meta, _SingletonMeta):
        return meta
    if meta is type:
        return _SingletonMeta
    # type(), not _SingletonMeta(): the metaclass itself must not be a singleton
    return type(f"Singleton{meta.__name__}", (_SingletonMeta, meta), {"__module__": __name__})


def singleton(cls: T) -> T:
    """Class decorator: make `cls` a singleton, like inheriting from Singleton.

    The result is still a class (a subclass of `cls`, with the same name and docstring): isinstance(),
    subclassing, class methods and attributes keep working, and so does a class that already has a
    metaclass (ABC...). The original class is in `__wrapped__`. A class that is already a singleton
    is returned unchanged.
    """
    if not isinstance(cls, type):
        raise TypeError(f"@singleton decorates a class, not {type(cls).__name__}")
    if isinstance(cls, _SingletonMeta):
        return cls
    meta = _singleton_metaclass(type(cls))
    namespace = {
        "__module__": cls.__module__,
        "__qualname__": cls.__qualname__,
        "__doc__": cls.__doc__,
        "__wrapped__": cls,
        "__slots__": (),   # no extra __dict__ when the class uses __slots__
    }
    return meta(cls.__name__, (cls,), namespace)
