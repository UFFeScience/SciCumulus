"""The two interfaces of cloud mode, :class:`CloudProvider` and :class:`VmSizer`, and their data."""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import ClassVar

from scicumulus.model import WorkflowSpec
from scicumulus.provenance.store import ProvenanceStore

CLUSTER_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}")


class CloudError(RuntimeError):
    """A provider or sizer cannot do what was asked (bad options, no credentials, no capacity)."""


@dataclass(frozen=True, slots=True)
class VmRequest:
    """``count`` machines of one type, each running a worker with ``slots`` slots."""

    vm_type: str  # the provider's machine type; "" for a provider with one kind of machine
    count: int
    slots: int


@dataclass(frozen=True, slots=True)
class SizingRequest:
    spec: WorkflowSpec  # its <constraint> limits and <vm> types, for sizers that use them
    workers: int | None = None  # what the command line asked for
    slots: int | None = None
    vm_type: str | None = None
    store: ProvenanceStore | None = None  # earlier executions, for sizers that learn from them


class VmSizer(ABC):
    """Decides how many machines of which types to start (the original's GraspCC dimensioner)."""

    name: ClassVar[str]

    @abstractmethod
    def size(self, request: SizingRequest) -> list[VmRequest]: ...


@dataclass(frozen=True, slots=True)
class WorkerLaunch:
    """What every machine of a cluster runs: a persistent worker for one coordinator."""

    spec: WorkflowSpec
    cluster: str
    coordinator: str  # HOST:PORT, as the machines reach it
    token: str | None = None

    @property
    def shared_folders(self) -> list[Path]:
        """The folders every machine needs at the same path: the workflow's and the experiment's."""
        folders = [self.spec.workflow_dir.resolve()]
        experiment = self.spec.expdir.resolve()
        if not experiment.is_relative_to(folders[0]):
            folders.append(experiment)
        return folders

    def worker_name(self, n: int | str) -> str:
        return f"scicumulus-{self.cluster}-{n}"

    def worker_args(self, name: str, slots: int) -> list[str]:
        """``scicumulus`` arguments of a worker; the token goes in SCICUMULUS_TOKEN, not here."""
        return ["worker", self.coordinator, "--persistent", "--slots", str(slots), "--name", name]


@dataclass(frozen=True, slots=True)
class Machine:
    id: str
    name: str
    state: str  # in the provider's words: running, pending, exited, ...
    vm_type: str = ""
    address: str = ""


class CloudProvider(ABC):
    """Starts, lists and stops the worker machines of a named cluster.

    A provider is made from ``options`` (``-o KEY=VALUE`` on the command line); it must refuse
    options it does not know. Its methods raise :class:`CloudError` for what the user can fix.
    """

    name: ClassVar[str]
    costs_money: ClassVar[bool] = False  # ask before starting machines
    # how machines reach the computer that runs the coordinator, when the provider knows it
    coordinator_host: ClassVar[str | None] = None

    def __init__(self, options: dict[str, str]) -> None:
        self.options = dict(options)

    def option(self, key: str, default: str | None = None) -> str | None:
        return self.options.pop(key, default)

    def check_options(self, accepted: str) -> None:
        """Call once the options are read: any left over is a mistake."""
        if self.options:
            unknown = ", ".join(sorted(self.options))
            raise CloudError(f"the {self.name} provider has no option {unknown} (it takes: {accepted})")

    @abstractmethod
    def start(self, launch: WorkerLaunch, plan: list[VmRequest]) -> list[Machine]:
        """Start the machines of ``plan``, each running a worker as ``launch`` says."""

    @abstractmethod
    def machines(self, cluster: str) -> list[Machine]:
        """The machines of ``cluster`` that are not gone."""

    @abstractmethod
    def stop(self, cluster: str) -> list[Machine]:
        """Stop the machines of ``cluster`` and free what was made for it; returns them."""


def check_cluster_name(name: str) -> str:
    if not CLUSTER_NAME.fullmatch(name):
        raise CloudError(
            f"cluster name {name!r}: use letters, digits, '-' and '_' (at most 63, starting with a "
            "letter or digit)"
        )
    return name
