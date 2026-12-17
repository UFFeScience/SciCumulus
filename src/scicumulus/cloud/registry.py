"""Find providers and sizers by name: built-in, then the entry points of installed packages."""

from __future__ import annotations

import importlib
from importlib.metadata import entry_points
from typing import Any

from scicumulus.cloud.base import CloudError, CloudProvider, VmSizer

PROVIDER_GROUP = "scicumulus.providers"
SIZER_GROUP = "scicumulus.sizers"
BUILTIN_PROVIDERS = {
    "static": "scicumulus.cloud.static:StaticProvider",
    "docker": "scicumulus.cloud.docker:DockerProvider",
    "aws": "scicumulus.cloud.aws:AwsProvider",
}
BUILTIN_SIZERS = {"fixed": "scicumulus.cloud.sizing:FixedSizer"}


def _names(group: str, builtins: dict[str, str]) -> list[str]:
    return [*builtins, *sorted(ep.name for ep in entry_points(group=group) if ep.name not in builtins)]


def provider_names() -> list[str]:
    return _names(PROVIDER_GROUP, BUILTIN_PROVIDERS)


def sizer_names() -> list[str]:
    return _names(SIZER_GROUP, BUILTIN_SIZERS)


def _load(group: str, builtins: dict[str, str], name: str, what: str) -> Any:
    if name in builtins:
        module, _, attribute = builtins[name].partition(":")
        return getattr(importlib.import_module(module), attribute)
    for ep in entry_points(group=group, name=name):
        return ep.load()
    raise CloudError(f"no {what} named {name!r} (available: {', '.join(_names(group, builtins))})")


def load_provider(name: str, options: dict[str, str]) -> CloudProvider:
    cls = _load(PROVIDER_GROUP, BUILTIN_PROVIDERS, name, "provider")
    if not (isinstance(cls, type) and issubclass(cls, CloudProvider)):
        raise CloudError(f"provider {name!r} is not a CloudProvider")
    return cls(options)


def load_sizer(name: str) -> VmSizer:
    cls = _load(SIZER_GROUP, BUILTIN_SIZERS, name, "sizer")
    if not (isinstance(cls, type) and issubclass(cls, VmSizer)):
        raise CloudError(f"sizer {name!r} is not a VmSizer")
    return cls()
