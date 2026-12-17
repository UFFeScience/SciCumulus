"""Cloud mode: the worker machines of a cluster come from a provider, sized by a VM sizer.

A provider starts, lists and stops the machines of a named cluster. Every machine runs a
persistent worker (``scicumulus worker --persistent``) that connects to the coordinator, so
machines need no inbound ports and the coordinator need not know their addresses. The
workflow and experiment folders must be shared, at the same paths, as in cluster mode.

Providers and sizers are found by name: the built-in ones (providers ``static``, ``docker``,
``aws``; sizer ``fixed``), then the entry points ``scicumulus.providers`` and
``scicumulus.sizers`` of installed packages, so a new cloud or a sizing heuristic such as
GraspCC plugs in without changing SciCumulus.
"""

from scicumulus.cloud.base import (
    CloudError,
    CloudProvider,
    Machine,
    SizingRequest,
    VmRequest,
    VmSizer,
    WorkerLaunch,
)
from scicumulus.cloud.registry import load_provider, load_sizer, provider_names, sizer_names

__all__ = [
    "CloudError",
    "CloudProvider",
    "Machine",
    "SizingRequest",
    "VmRequest",
    "VmSizer",
    "WorkerLaunch",
    "load_provider",
    "load_sizer",
    "provider_names",
    "sizer_names",
]
