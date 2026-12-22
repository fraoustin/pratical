"""
ConfigParser with section inheritance, and automatic casting of configuration values.

A section inherits the options of another section through its `from` option (the name is configurable)::

    [DEFAULT]
    vara = default vara

    [modeone]
    varb = varb
    varc = varc from mode one

    [modetwo]
    from = modeone
    varb = varb from modetwo

    config["modetwo"]["varc"]   # 'varc from mode one'

An option is looked up in `vars`, then in the section itself, then in its parent, the parent of its
parent... and last in the DEFAULT section. Inherited values are interpolated in the context of the
section that is read, like the values of the DEFAULT section.

Only the standard library is used: no extra is needed, and importing this module has no side effect.
"""
import configparser
import io
import math
import os
from collections import ChainMap
from configparser import _UNSET, NoSectionError
from typing import IO, Any, Iterable

__all__ = ["ConfigParser", "InheritanceError", "cast_value"]

StrPath = str | bytes | os.PathLike


class InheritanceError(configparser.Error):
    """The inheritance chain of a section is broken: missing parent section or cycle."""


def cast_value(value: Any) -> Any:
    """Convert a configuration string to a bool, an int or a float when it looks like one.

    'true' / 'false' (any case) give a bool, '42' an int, '3.14' or '1e3' a float; anything else
    (also 'nan' and 'inf') is returned unchanged, like a value that is not a string (e.g. None).
    Usable as a ConfigParser converter: `ConfigParser(converters={"value": cast_value})`.
    """
    if not isinstance(value, str):
        return value
    text = value.strip()
    lowered = text.lower()
    if lowered in ("true", "false"):
        return lowered == "true"
    try:
        return int(text)
    except ValueError:
        pass
    try:
        number = float(text)
    except ValueError:
        return value
    return number if math.isfinite(number) else value


class ConfigParser(configparser.ConfigParser):
    """configparser.ConfigParser where a section inherits the options of the section named by its `from` option.

    Every reading method sees the inherited options: `get()`, `getint()`... , `has_option()`,
    `options()`, `items()` and the section proxies (`config["dev"]["host"]`, `"host" in config["dev"]`,
    `dict(config["dev"])`). The option `from` is read raw (without interpolation) and only in the
    section itself, never in DEFAULT; it is kept as a normal option, so `write()` writes it back.

    `read()` remembers the file when it is given a single path: `write()` without argument writes
    the configuration back to that file.
    """

    def __init__(self, *args: Any, inherited: str = "from", **kwargs: Any) -> None:
        """Same arguments as configparser.ConfigParser, plus `inherited`: the name of the inheritance option."""
        super().__init__(*args, **kwargs)
        self._inherited = inherited
        self._filename: StrPath | None = None
        self._filename_encoding: str | None = None

    # ---------- inheritance ----------

    @property
    def inherited(self) -> str:
        """Name of the option that gives the parent section (default 'from')."""
        return self._inherited

    def ancestors(self, section: str) -> list[str]:
        """Return the parent sections of `section`, closest first (DEFAULT not included).

        Raise NoSectionError if `section` does not exist, InheritanceError if a parent is missing
        or if the chain loops.
        """
        if section == self.default_section:
            return []
        if section not in self._sections:
            raise NoSectionError(section)
        key = self.optionxform(self._inherited)
        chain: list[str] = []
        current = section
        while True:
            parent = self._sections[current].get(key)
            parent = parent.strip() if parent else ""
            if not parent or parent == self.default_section:
                return chain
            if parent == section or parent in chain:
                cycle = " -> ".join([section, *chain, parent])
                raise InheritanceError(f"Inheritance cycle between sections: {cycle}")
            if parent not in self._sections:
                raise InheritanceError(
                    f"Section {current!r} inherits from section {parent!r}, which does not exist")
            chain.append(parent)
            current = parent

    def _chain(self, section: str) -> list[dict]:
        """Return the option dicts to look up for `section`: itself, its ancestors, DEFAULT."""
        if section == self.default_section:
            return [self._defaults]
        if section not in self._sections:
            raise NoSectionError(section)
        return [self._sections[section], *(self._sections[s] for s in self.ancestors(section)), self._defaults]

    def _unify_values(self, section: str, vars: dict | None) -> ChainMap:
        """Lookup order used by get(): vars, the section, its ancestors, DEFAULT.

        Overrides the (private but stable since Python 3.2) method of RawConfigParser.
        """
        vardict = {}
        if vars:
            for key, value in vars.items():
                vardict[self.optionxform(key)] = None if value is None else str(value)
        return ChainMap(vardict, *self._chain(section))

    def has_option(self, section: str, option: str) -> bool:
        """Like ConfigParser.has_option(), the inherited options included."""
        if not section or section == self.default_section or section not in self._sections:
            return super().has_option(section, option)
        option = self.optionxform(option)
        return any(option in options for options in self._chain(section))

    def options(self, section: str) -> list[str]:
        """Like ConfigParser.options(): the options of the section, then the inherited ones, then DEFAULT's."""
        if section not in self._sections:
            raise NoSectionError(section)
        names: dict[str, None] = {}
        for options in self._chain(section):
            names.update(dict.fromkeys(options))
        return list(names)

    def items(self, section: Any = _UNSET, raw: bool = False, vars: dict | None = None) -> Any:
        """Like ConfigParser.items(): with a section, its (name, value) pairs, the inherited ones included."""
        if section is _UNSET:
            return super().items()
        lookup = self._unify_values(section, vars)
        names = list(self._defaults) if section == self.default_section else self.options(section)
        if raw:
            return [(name, lookup[name]) for name in names]
        return [(name, self._interpolation.before_get(self, section, name, lookup[name], lookup))
                for name in names]

    # ---------- file ----------

    @property
    def filename(self) -> StrPath | None:
        """File given to the last read() called with a single path, used by write() without argument."""
        return self._filename

    def read(self, filenames: StrPath | Iterable[StrPath], encoding: str | None = None) -> list[str]:
        """Like ConfigParser.read(); a single path is remembered for write() without argument."""
        if isinstance(filenames, (str, bytes, os.PathLike)):
            self._filename = filenames
            self._filename_encoding = encoding
        return super().read(filenames, encoding)

    def write(self, fp: IO[str] | None = None, space_around_delimiters: bool = True) -> None:
        """Like ConfigParser.write(); without `fp`, write to the file given to read().

        Raise ValueError when there is no `fp` and read() was never called with a single path.
        """
        if fp is not None:
            super().write(fp, space_around_delimiters)
            return
        if self._filename is None:
            raise ValueError("No file to write to: call read() with a single path first, or pass a file object")
        with open(self._filename, "w", encoding=io.text_encoding(self._filename_encoding)) as fh:
            super().write(fh, space_around_delimiters)
