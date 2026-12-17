"""Machines you already have, reached with SSH.

Every remote action is a shell script sent on the standard input of ``ssh HOST sh -s``, so the
token never shows on a command line. Workers run in the background on their host, logging to
``<experiment dir>/.workers/<name>.log`` on the shared folder.
"""

from __future__ import annotations

import shlex
import subprocess
import time

from scicumulus.cloud.base import CloudError, CloudProvider, Machine, VmRequest, WorkerLaunch

STOP_WAIT = 20.0  # seconds a stopped worker gets to hand its activations back


class StaticProvider(CloudProvider):
    """Options: ``hosts`` (required, comma-separated; repeat a host for more workers on it),
    ``ssh`` (the SSH command, default ``ssh``; e.g. ``ssh -i key -l user``) and ``command``
    (how to run SciCumulus on the hosts, default ``scicumulus``)."""

    name = "static"

    def __init__(self, options: dict[str, str]) -> None:
        super().__init__(options)
        hosts = self.option("hosts")
        self.ssh = shlex.split(self.option("ssh", "ssh") or "ssh")
        self.command = self.option("command", "scicumulus") or "scicumulus"
        self.check_options("hosts, ssh, command")
        if not hosts:
            raise CloudError("the static provider needs its machines: -o hosts=HOST1,HOST2,...")
        self.hosts = [h.strip() for h in hosts.split(",") if h.strip()]

    def _remote(self, host: str, script: str, check: bool = True) -> str:
        try:
            done = subprocess.run(
                [*self.ssh, host, "sh", "-s"], input=script, capture_output=True, text=True, timeout=60
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            raise CloudError(f"{host}: {e}") from e
        if check and done.returncode != 0:
            raise CloudError(f"{host}: {done.stderr.strip() or f'exit status {done.returncode}'}")
        return done.stdout

    def start(self, launch: WorkerLaunch, plan: list[VmRequest]) -> list[Machine]:
        wanted = sum(r.count for r in plan)
        if wanted > len(self.hosts):
            raise CloudError(f"{wanted} machines asked for, but only {len(self.hosts)} host(s) are listed")
        if self.machines(launch.cluster):
            raise CloudError(f"cluster {launch.cluster} has workers running: stop them first ('cloud down')")
        logs = launch.spec.expdir.resolve() / ".workers"
        started = []
        n = 0
        for request in plan:
            for _ in range(request.count):
                host, name = self.hosts[n], launch.worker_name(n)
                n += 1
                args = [*shlex.split(self.command), *launch.worker_args(name, request.slots)]
                log = logs / f"{name}.log"
                script = "set -e\n"
                if launch.token:
                    script += f"export SCICUMULUS_TOKEN={shlex.quote(launch.token)}\n"
                script += (
                    f"mkdir -p {shlex.quote(str(logs))}\n"
                    f"nohup {shlex.join(args)} >{shlex.quote(str(log))} 2>&1 </dev/null &\n"
                    "echo $!\n"
                )
                pid = self._remote(host, script).strip()
                started.append(Machine(f"{host}:{pid}", name, "running", request.vm_type, host))
        return started

    def _workers(self, host: str, cluster: str) -> list[tuple[str, str]]:
        """(pid, worker name) of the cluster's workers on ``host``."""
        marker = f"--name scicumulus-{cluster}-"
        found = []
        for line in self._remote(host, "ps -eo pid=,args=\n").splitlines():
            pid, _, args = line.strip().partition(" ")
            if " worker " in args and marker in args:
                found.append((pid, args.split(marker, 1)[1].split()[0]))
        return found

    def machines(self, cluster: str) -> list[Machine]:
        found: dict[tuple[str, str], Machine] = {}
        for host in dict.fromkeys(self.hosts):
            for pid, n in self._workers(host, cluster):
                # a machine listed under two names shows the same worker twice: keep the first
                found.setdefault(
                    (pid, n), Machine(f"{host}:{pid}", f"scicumulus-{cluster}-{n}", "running", address=host)
                )
        return list(found.values())

    def stop(self, cluster: str) -> list[Machine]:
        """SIGTERM: a waiting worker exits, a busy one hands its activations back; SIGKILL after a while."""
        running = self.machines(cluster)
        by_host: dict[str, list[str]] = {}
        for m in running:
            by_host.setdefault(m.address, []).append(m.id.rpartition(":")[2])
        for host, pids in by_host.items():
            self._remote(host, f"kill -TERM {' '.join(pids)} 2>/dev/null || true\n", check=False)
        deadline = time.monotonic() + STOP_WAIT
        while self.machines(cluster) and time.monotonic() < deadline:
            time.sleep(0.5)
        for m in self.machines(cluster):
            self._remote(
                m.address, f"kill -KILL {m.id.rpartition(':')[2]} 2>/dev/null || true\n", check=False
            )
        return running
