"""Worker containers on a Docker engine (this machine's, or the one ``DOCKER_HOST`` names).

Each container runs a persistent worker from the SciCumulus image, with the shared folders
mounted at the same paths and the user of this process, and reaches a coordinator on this
machine at ``host.docker.internal``. Containers carry the label ``scicumulus.cluster``.
"""

from __future__ import annotations

import os
from typing import Any

from scicumulus.cloud.base import CloudError, CloudProvider, Machine, VmRequest, WorkerLaunch

LABEL_CLUSTER = "scicumulus.cluster"
LABEL_ROLE = "scicumulus.role"
STOP_WAIT = 20  # seconds a stopped worker gets to hand its activations back


class DockerProvider(CloudProvider):
    """Options: ``image`` (default ``scicumulus:latest``, built by ``docker compose build``) and
    ``network`` (a Docker network for the containers, default Docker's bridge)."""

    name = "docker"
    coordinator_host = "host.docker.internal"

    def __init__(self, options: dict[str, str]) -> None:
        super().__init__(options)
        self.image = self.option("image", "scicumulus:latest") or "scicumulus:latest"
        self.network = self.option("network")
        self.check_options("image, network")
        try:
            import docker
            import docker.errors
        except ImportError as e:  # pragma: no cover - the extra is not installed
            raise CloudError("the docker provider needs the Docker SDK: install scicumulus[docker]") from e
        self.errors = docker.errors
        try:
            self.client = docker.from_env()
            self.client.ping()
        except docker.errors.DockerException as e:
            raise CloudError(f"cannot reach Docker: {e}") from e

    def _containers(self, cluster: str) -> list[Any]:
        return list(self.client.containers.list(all=True, filters={"label": f"{LABEL_CLUSTER}={cluster}"}))

    def start(self, launch: WorkerLaunch, plan: list[VmRequest]) -> list[Machine]:
        if self._containers(launch.cluster):
            raise CloudError(f"cluster {launch.cluster} has containers: remove them first ('cloud down')")
        try:
            self.client.images.get(self.image)
        except self.errors.ImageNotFound as e:
            raise CloudError(
                f"image {self.image} not found: build it with 'docker compose build' "
                "(or 'docker build -t scicumulus .')"
            ) from e
        volumes = {str(folder): {"bind": str(folder), "mode": "rw"} for folder in launch.shared_folders}
        environment = {"SCICUMULUS_TOKEN": launch.token} if launch.token else {}
        started = []
        n = 0
        try:
            for request in plan:
                for _ in range(request.count):
                    name = launch.worker_name(n)
                    n += 1
                    container = self.client.containers.run(
                        self.image,
                        command=launch.worker_args(name, request.slots),
                        name=name,
                        detach=True,
                        labels={LABEL_CLUSTER: launch.cluster, LABEL_ROLE: "worker"},
                        environment=environment,
                        user=f"{os.getuid()}:{os.getgid()}",
                        volumes=volumes,
                        extra_hosts={"host.docker.internal": "host-gateway"},
                        network=self.network,
                    )
                    started.append(self._machine(container))
        except self.errors.DockerException as e:
            raise CloudError(f"cannot start a worker container: {e}") from e
        return started

    def _machine(self, container: Any) -> Machine:
        container.reload()
        return Machine(container.short_id, container.name, container.status, self.image)

    def machines(self, cluster: str) -> list[Machine]:
        return [self._machine(c) for c in self._containers(cluster)]

    def stop(self, cluster: str) -> list[Machine]:
        """SIGTERM first: a waiting worker exits, a busy one hands its activations back."""
        stopped = []
        for container in self._containers(cluster):
            machine = self._machine(container)
            try:
                container.stop(timeout=STOP_WAIT)
                container.remove(force=True)
            except self.errors.NotFound:
                pass
            except self.errors.DockerException as e:
                raise CloudError(f"cannot remove container {container.name}: {e}") from e
            stopped.append(machine)
        return stopped
