"""
Custom logging levels (ANALYZE, METRIC, AUDIT, SECURITY), the @logging.metric and @logging.analyze
decorators, and helpers to configure the root logger.

Importing this module is enough to install the levels: logging.analyze(), logging.metric(),
logging.audit() and logging.security() become available everywhere, as functions of the `logging`
module and as methods of every `logging.Logger`.
"""
import functools
import inspect
import logging
import sys
import time
from typing import Any, Callable

import rich.themes
from rich.theme import Theme

__all__ = [
    "ANALYZE", "METRIC", "AUDIT", "SECURITY",
    "add_logging_level", "clean_log", "setup_logging", "mask", "metric_root", "analyze_root",
]

ANALYZE = 15
METRIC = 16
AUDIT = 60
SECURITY = 80


################ levels ###############################################

def _log(level: int, message: Any, args: tuple, kwargs: dict) -> None:
    """Log on the root logger so that the reported source line is the caller's, not this module's.

    Every frame of this module on top of the stack (decorators stacked included) is skipped.
    """
    depth = 0
    frame = sys._getframe(0)
    while frame is not None and frame.f_code.co_filename == __file__:
        depth += 1
        frame = frame.f_back
    kwargs["stacklevel"] = kwargs.get("stacklevel", 1) + depth
    logging.log(level, message, *args, **kwargs)


def add_logging_level(level_name: str, level_num: int) -> None:
    """Register a logging level and add the matching `logging.<name>()` and `Logger.<name>()` helpers."""
    logging.addLevelName(level_num, level_name)

    def log_for_level(self: logging.Logger, message: Any, *args: Any, **kwargs: Any) -> None:
        if self.isEnabledFor(level_num):
            kwargs["stacklevel"] = kwargs.get("stacklevel", 1) + 1
            self._log(level_num, message, args, **kwargs)

    def log_to_root(message: Any, *args: Any, **kwargs: Any) -> None:
        _log(level_num, message, args, kwargs)

    setattr(logging.Logger, level_name.lower(), log_for_level)
    setattr(logging, level_name.lower(), log_to_root)


add_logging_level("ANALYZE", ANALYZE)
add_logging_level("METRIC", METRIC)
add_logging_level("AUDIT", AUDIT)
add_logging_level("SECURITY", SECURITY)


################ decorators ###########################################

def metric_root(arg: Any = None, *args: Any, **kwargs: Any) -> Any:
    """`logging.metric`: log a message at METRIC level, or decorate a function (sync or async).

    As a decorator, it logs the call (INFO), the duration (METRIC) and the error (ERROR) if any.
    """
    if not callable(arg):
        return _log(METRIC, arg, args, kwargs)
    func = arg

    if inspect.iscoroutinefunction(func):
        @functools.wraps(func)
        async def async_wrapper(*f_args: Any, **f_kwargs: Any) -> Any:
            _log(logging.INFO, f"Call {func.__name__}", (), {})
            start = time.perf_counter()
            try:
                return await func(*f_args, **f_kwargs)
            except Exception as err:
                _log(logging.ERROR, f"{func.__name__} : {err}", (), {})
                raise
            finally:
                _log(METRIC, f"Completed {func.__name__} in {time.perf_counter() - start:.2f} seconds", (), {})
        return async_wrapper

    @functools.wraps(func)
    def wrapper(*f_args: Any, **f_kwargs: Any) -> Any:
        _log(logging.INFO, f"Call {func.__name__}", (), {})
        start = time.perf_counter()
        try:
            return func(*f_args, **f_kwargs)
        except Exception as err:
            _log(logging.ERROR, f"{func.__name__} : {err}", (), {})
            raise
        finally:
            _log(METRIC, f"Completed {func.__name__} in {time.perf_counter() - start:.2f} seconds", (), {})
    return wrapper


def _log_arguments(func: Callable, f_args: tuple, f_kwargs: dict) -> None:
    """Log each argument of a call at ANALYZE level, by name when the signature allows it."""
    try:
        bound = inspect.signature(func).bind_partial(*f_args, **f_kwargs)
        for name, value in bound.arguments.items():
            _log(ANALYZE, f"  {name} = {value!r}", (), {})
    except (TypeError, ValueError):
        for index, value in enumerate(f_args):
            _log(ANALYZE, f"  arg[{index}] = {value!r}", (), {})
        for name, value in f_kwargs.items():
            _log(ANALYZE, f"  {name} = {value!r}", (), {})


def analyze_root(arg: Any = None, *args: Any, **kwargs: Any) -> Any:
    """`logging.analyze`: log a message at ANALYZE level, or decorate a function (sync or async).

    As a decorator, it logs the call, every argument and the result at ANALYZE level, and the error
    (ERROR) if any. Arguments and results are logged with repr(): do not use it on functions that
    receive secrets.
    """
    if not callable(arg):
        return _log(ANALYZE, arg, args, kwargs)
    func = arg

    if inspect.iscoroutinefunction(func):
        @functools.wraps(func)
        async def async_wrapper(*f_args: Any, **f_kwargs: Any) -> Any:
            _log(ANALYZE, f"Call {func.__name__}", (), {})
            _log_arguments(func, f_args, f_kwargs)
            try:
                result = await func(*f_args, **f_kwargs)
            except Exception as err:
                _log(logging.ERROR, f"{func.__name__} : {err}", (), {})
                raise
            _log(ANALYZE, f"Completed {func.__name__} -> {result!r}", (), {})
            return result
        return async_wrapper

    @functools.wraps(func)
    def wrapper(*f_args: Any, **f_kwargs: Any) -> Any:
        _log(ANALYZE, f"Call {func.__name__}", (), {})
        _log_arguments(func, f_args, f_kwargs)
        try:
            result = func(*f_args, **f_kwargs)
        except Exception as err:
            _log(logging.ERROR, f"{func.__name__} : {err}", (), {})
            raise
        _log(ANALYZE, f"Completed {func.__name__} -> {result!r}", (), {})
        return result
    return wrapper


logging.metric = metric_root
logging.analyze = analyze_root


################ setup ################################################

def clean_log(root: logging.Logger) -> None:
    """Remove the handlers of every descendant of `root` and make them propagate to it."""
    for child in root.getChildren():
        child.handlers.clear()
        child.propagate = True
        clean_log(child)


def setup_logging(level: str = "METRIC",
                  fmt: str = "%(asctime)s %(levelname)-8s %(message)s",
                  datefmt: str = "%Y/%m/%d %H:%M:%S",
                  rich_output: bool = False) -> logging.Logger:
    """Configure a single handler on the root logger: Rich console output, or plain text.

    An unknown level falls back to INFO. Returns the root logger.
    """
    root = logging.getLogger()
    root.handlers.clear()
    clean_log(root)
    if rich_output:
        from rich.logging import RichHandler
        handler: logging.Handler = RichHandler(
            show_time=True,
            show_level=True,
            show_path=True,
            log_time_format=datefmt,
            omit_repeated_times=False,
        )
    else:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter(fmt=fmt, datefmt=datefmt))
    root.addHandler(handler)
    root.setLevel(logging.getLevelNamesMapping().get(str(level).upper(), logging.INFO))
    return root


def mask(secret: str | None) -> str:
    """Hide a secret before logging it: keep only its last 5 characters when it is long enough."""
    secret = secret or ""
    return f"****{secret[-5:]}" if len(secret) > 10 else "*" * 10


################ rich theme ###########################################

rich.themes.DEFAULT = Theme({
    "logging.level.audit": "purple",
    "logging.level.analyze": "grey66",
    "logging.level.metric": "dark_cyan",
    "logging.level.security": "magenta",
    "logging.level.error": "deep_pink2",
    "logging.level.critical": "bold red1",
})
