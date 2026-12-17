"""Time SciCumulus on a workflow of short activations, to see what the engine itself costs.

The workflow is one MAP activity whose command writes a one-tuple relation, so almost all
the time is the engine's: handing out activations, workspaces, provenance. From the
repository root:

    uv run python scripts/benchmark.py                        # local mode, SQLite, 8 slots
    uv run python scripts/benchmark.py --workers 2 --slots 4  # a coordinator and 2 workers
    uv run python scripts/benchmark.py --db postgresql://USER@HOST/DATABASE  # (PGPASSWORD)
    uv run python scripts/benchmark.py --bare                 # the commands alone, no engine

Everything runs on this machine, in a temporary folder.
"""

from __future__ import annotations

import argparse
import re
import socket
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

COMMAND = r"printf 'ID;T2\n%s;%s\n' %=ID% $((%=T2% * 2)) > ERelation.txt"
FINISHED = re.compile(r"finished in ([\d.]+) s")


def write_workflow(folder: Path, activations: int, cores: int) -> Path:
    (folder / "exp").mkdir(parents=True)
    (folder / "exp" / "input.dataset").write_text(
        "ID;T2\n" + "".join(f"{i};{i}\n" for i in range(activations))
    )
    source = folder / "SciCumulus.xml"
    source.write_text(f"""<SciCumulus>
  <environment type="LOCAL"/>
  <constraint workflow_exectag="bench-1" cores="{cores}"/>
  <workspace workflow_dir="{folder}"/>
  <conceptualWorkflow tag="bench" description="benchmark">
    <activity tag="act1" type="MAP" activation="{COMMAND.replace("'", "&apos;")}">
      <relation reltype="Input" name="IAct1"/>
      <relation reltype="Output" name="OAct1"/>
      <field name="ID" type="float" input="IAct1" output="OAct1" decimalplaces="0"/>
      <field name="T2" type="float" input="IAct1" output="OAct1" decimalplaces="0"/>
    </activity>
  </conceptualWorkflow>
  <executionWorkflow tag="bench" execmodel="DYN_FAF" max_failure="1" expdir="%=WFDIR%/exp">
    <relation name="IAct1" filename="input.dataset"/>
  </executionWorkflow>
</SciCumulus>
""")
    return source


def scicumulus(*args: str) -> list[str]:
    return [sys.executable, "-m", "scicumulus", *args]


def engine_time(output: str) -> float:
    found = FINISHED.search(output)
    if not found:
        sys.exit(f"no summary in the output:\n{output}")
    return float(found.group(1))


def run_local(source: Path, slots: int, db: list[str]) -> float:
    done = subprocess.run(
        scicumulus("run", str(source), "-q", "--restart", "--cores", str(slots), *db),
        capture_output=True,
        text=True,
    )
    if done.returncode != 0:
        sys.exit(done.stderr)
    return engine_time(done.stdout + done.stderr)


def run_cluster(source: Path, workers: int, slots: int, db: list[str]) -> float:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    address = f"127.0.0.1:{port}"
    coordinator = subprocess.Popen(
        scicumulus("coordinator", str(source), "-q", "--restart", "--listen", address, *db),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    started = [
        subprocess.Popen(
            scicumulus("worker", address, "--slots", str(slots), "--name", f"bench-{n}"),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        for n in range(workers)
    ]
    output, _ = coordinator.communicate()
    for worker in started:
        worker.wait(30)
    if coordinator.returncode != 0:
        sys.exit(output)
    return engine_time(output)


def run_bare(folder: Path, activations: int, slots: int) -> float:
    def one(i: int) -> None:
        workspace = folder / "bare" / str(i)
        workspace.mkdir(parents=True)
        command = COMMAND.replace("%=ID%", str(i)).replace("%=T2%", str(i))
        subprocess.run(["sh", "-c", command], cwd=workspace, check=True)

    start = time.monotonic()
    with ThreadPoolExecutor(slots) as pool:
        list(pool.map(one, range(activations)))
    return time.monotonic() - start


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--activations", type=int, default=10_000)
    parser.add_argument("--slots", type=int, default=8, help="slots in local mode, or per worker")
    parser.add_argument("--workers", type=int, default=0, help="worker processes (0: local mode)")
    parser.add_argument("--db", help="provenance database (default: SQLite in the temporary folder)")
    parser.add_argument("--bare", action="store_true", help="run the commands alone, without SciCumulus")
    args = parser.parse_args()
    db = ["--db", args.db] if args.db else []
    with tempfile.TemporaryDirectory(prefix="scicumulus-bench-") as tmp:
        folder = Path(tmp)
        if args.bare:
            what, seconds = (
                f"bare commands, {args.slots} at a time",
                run_bare(folder, args.activations, args.slots),
            )
        else:
            source = write_workflow(folder / "wf", args.activations, args.slots)
            store = "PostgreSQL" if args.db else "SQLite"
            if args.workers:
                what = f"coordinator and {args.workers} worker(s) x {args.slots} slot(s), {store}"
                seconds = run_cluster(source, args.workers, args.slots, db)
            else:
                what = f"local mode, {args.slots} slot(s), {store}"
                seconds = run_local(source, args.slots, db)
    rate = args.activations / seconds
    print(f"{what}: {args.activations} activations in {seconds:.1f} s ({rate:.0f} per second)")


if __name__ == "__main__":
    main()
