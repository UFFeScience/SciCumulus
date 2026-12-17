"""The built-in VM sizer. GraspCC, the original's sizing heuristic, is not ported: it plugs in as a
:class:`~scicumulus.cloud.base.VmSizer` (entry point ``scicumulus.sizers``)."""

from __future__ import annotations

from scicumulus.cloud.base import CloudError, SizingRequest, VmRequest, VmSizer

DEFAULT_WORKERS = 2


class FixedSizer(VmSizer):
    """``--workers`` machines (2 by default) of one type: ``--vm-type``, else the file's first <vm>.

    Each worker gets ``--slots`` slots, else the cores of its <vm>, else 1. The file's
    ``max_vm_amount`` is a limit; its time and cost limits are not used (a sizer like GraspCC
    would use them).
    """

    name = "fixed"

    def size(self, request: SizingRequest) -> list[VmRequest]:
        cloud = request.spec.cloud
        types = cloud.vm_types if cloud else []
        chosen = request.vm_type or (types[0].type if types else "")
        cores = next((vm.cores for vm in types if vm.type == chosen and vm.cores > 0), None)
        workers = DEFAULT_WORKERS if request.workers is None else request.workers
        limit = cloud.limits.get("max_vm_amount") if cloud else None
        if limit is not None and workers > limit:
            raise CloudError(f"{workers} machines asked for, but the file allows {limit:g} (max_vm_amount)")
        if workers < 1:
            raise CloudError("a cluster needs at least one machine")
        return [VmRequest(chosen, workers, request.slots or cores or 1)]
