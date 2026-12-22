"""
pratical: basic building blocks shared by Python projects.

- logs: custom logging levels (ANALYZE, METRIC, AUDIT, SECURITY), @logging.metric / @logging.analyze
  decorators, setup_logging(), mask() — installed as soon as `pratical` is imported;
- config: ConfigParser whose sections inherit from each other through a `from` option, cast_value();
- singletons: Singleton base class and @singleton decorator;
- DictAsClass: a dict whose keys are also attributes;
- decorate_all_methods / decorate_module_functions / decorate_module_classes / add_decorator:
  apply a decorator to a whole class, module or function;
- dbpool (extra `pratical[db]`): SQLAlchemy connection pool — DBPool, init_db, get_db, close_db;
- mcp (extra `pratical[mcp]`): HTTP layer of the MCP servers — build_app, TokenAuthMiddleware, uvicorn_log_config.
"""
import importlib
import inspect
import sys
from types import ModuleType
from typing import Any, Callable

from . import logs  # noqa: F401  (installs the custom logging levels on import)
from .logs import clean_log, mask, setup_logging  # noqa: F401
from .config import ConfigParser, InheritanceError, cast_value  # noqa: F401
from .singletons import Singleton, singleton  # noqa: F401

__version__ = "0.2.0"

__all__ = [
    "__version__",
    "logs", "clean_log", "mask", "setup_logging",
    "ConfigParser", "InheritanceError", "cast_value",
    "Singleton", "singleton",
    "DictAsClass",
    "decorate_all_methods", "decorate_module_functions", "decorate_module_classes", "add_decorator",
]   # the dbpool names are not listed: `import *` must work without SQLAlchemy

# Names served lazily by the optional `dbpool` module (needs SQLAlchemy: pip install pratical[db]).
_DBPOOL_NAMES = {"DBPool", "init_db", "get_db", "close_db"}


def __getattr__(name: str) -> Any:
    """Import the optional modules only when one of their names is used."""
    if name in _DBPOOL_NAMES:
        from . import dbpool
        return getattr(dbpool, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


################ DictAsClass ##########################################

class DictAsClass(dict):
    """A dict whose keys are also readable and writable as attributes, recursively.

    Nested dicts (also inside lists) become DictAsClass. Keys that collide with a dict method
    (`items`, `keys`, `copy`...) are only reachable with the `d["key"]` syntax.
    """

    @classmethod
    def from_dict(cls, data: dict) -> "DictAsClass":
        """Build a DictAsClass from a dict; raise TypeError for anything else."""
        if not isinstance(data, dict):
            raise TypeError(f"Entry is not a dict but {type(data).__name__}")
        return cls(data)

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        for key, value in self.items():
            super().__setitem__(key, self._wrap(value))

    @classmethod
    def _wrap(cls, value: Any) -> Any:
        """Turn dicts (also inside lists) into DictAsClass."""
        if isinstance(value, dict) and not isinstance(value, DictAsClass):
            return DictAsClass(value)
        if isinstance(value, list):
            return [cls._wrap(v) for v in value]
        return value

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError:
            raise AttributeError(f"Object has no attribute '{name}'") from None

    def __setattr__(self, name: str, value: Any) -> None:
        self[name] = value

    def __delattr__(self, name: str) -> None:
        try:
            del self[name]
        except KeyError:
            raise AttributeError(f"Object has no attribute '{name}'") from None

    def __setitem__(self, key: Any, value: Any) -> None:
        super().__setitem__(key, self._wrap(value))

    def to_dict(self) -> dict:
        """Return a plain dict, nested DictAsClass included."""
        def unwrap(value: Any) -> Any:
            if isinstance(value, DictAsClass):
                return value.to_dict()
            if isinstance(value, list):
                return [unwrap(v) for v in value]
            return value
        return {key: unwrap(value) for key, value in self.items()}


################ decorators ###########################################

def decorate_all_methods(decorator: Callable) -> Callable[[type], type]:
    """Class decorator: apply `decorator` to every method of the class, except the `__dunder__` ones."""
    def decorate(cls: type) -> type:
        for name, obj in list(vars(cls).items()):
            if inspect.isfunction(obj) and not name.startswith("__"):
                setattr(cls, name, decorator(obj))
        return cls
    return decorate


def decorate_module_functions(module_name: str, decorator: Callable, exclude: tuple = ()) -> None:
    """Apply `decorator` to every function defined in the (already imported) module, except `exclude`."""
    module = sys.modules[module_name]
    for name, obj in list(vars(module).items()):
        if inspect.isfunction(obj) and obj.__module__ == module_name and name not in exclude:
            setattr(module, name, decorator(obj))


def decorate_module_classes(module_name: str, decorator: Callable, exclude: tuple = ()) -> None:
    """Apply `decorator` to the methods of every class defined in the (already imported) module, except `exclude`."""
    module = sys.modules[module_name]
    for obj in list(vars(module).values()):
        if inspect.isclass(obj) and obj.__module__ == module_name and obj.__name__ not in exclude:
            decorate_all_methods(decorator)(obj)


def add_decorator(obj: ModuleType | type | Callable | str, decorator: Callable, exclude: tuple = ()) -> bool:
    """Apply `decorator` to a module (or module name, imported if needed), a class, a function or a method.

    - module: its functions and the methods of its classes, except the names in `exclude`;
    - class: all its methods;
    - function: replaced in its module (only the callers that look it up through the module see it);
    - bound method: replaced in its class, so for every instance.
    Return True when something was decorated, False otherwise.

    Only code that calls the object through its module or class sees the decorated version:
    a name already imported elsewhere with `from x import f` keeps the original.
    """
    if isinstance(obj, str):
        obj = importlib.import_module(obj)
    if inspect.ismodule(obj):
        decorate_module_functions(obj.__name__, decorator, exclude)
        decorate_module_classes(obj.__name__, decorator, exclude)
    elif inspect.isclass(obj):
        decorate_all_methods(decorator)(obj)
    elif inspect.isfunction(obj):
        module = sys.modules[obj.__module__]
        setattr(module, obj.__name__, decorator(obj))
    elif inspect.ismethod(obj):
        if inspect.isclass(obj.__self__):   # classmethod: keep it a classmethod
            setattr(obj.__self__, obj.__name__, classmethod(decorator(obj.__func__)))
        else:
            setattr(obj.__self__.__class__, obj.__name__, decorator(obj.__func__))
    else:
        return False
    return True
