"""Command discovery: every non-underscore module in this package is a command."""
from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Iterator
from types import ModuleType

COMMAND_PACKAGE = "arle.commands"


def iter_command_modules(package_name: str | None = None) -> Iterator[ModuleType]:
    """Import command modules in sorted name order.

    A command module exposes register(subparsers) and calls
    subparsers.add_parser(...) followed by parser.set_defaults(handler=...).
    """
    name = package_name or COMMAND_PACKAGE
    package = importlib.import_module(name)
    paths = getattr(package, "__path__", None)
    if not paths:
        raise RuntimeError(f"{name} is not a package")
    names = sorted(
        info.name
        for info in pkgutil.iter_modules(list(paths))
        if not info.name.startswith("_")
    )
    for module_name in names:
        yield importlib.import_module(f"{name}.{module_name}")
