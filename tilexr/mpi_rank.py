#!/usr/bin/env python3
"""Place eight official TileXR rank workers on each of the configured eight nodes."""
import base64
import json
import os
from pathlib import Path
import runpy
import socket
import subprocess
import sys
import time

BASE = Path(__file__).resolve().parent
MPI = "/usr/local/mpi/bin/mpirun"
COMMON = BASE/"src/tests/moonep_combine_ht/perf_suite/common"
ALLOWED_ENV = {"TILEXR_COMM_ID", "TILEXR_ENABLE_UDMA", "TILEXR_UDMA_SHARED_QP_COUNT",
               "TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT", "TILEXR_CLOCK_DRIFT_WINDOW_US"}


def placement():
    return json.loads((BASE/"placement.json").read_text())


def worker(command):
    config = placement()
    env = os.environ.copy()
    if config["flavor"] == "hydra":
        rank, total = int(env["PMI_RANK"]), int(env["PMI_SIZE"])
        env.update(OMPI_COMM_WORLD_RANK=str(rank), OMPI_COMM_WORLD_SIZE=str(total),
                   OMPI_COMM_WORLD_LOCAL_RANK=str(rank % 8), OMPI_COMM_WORLD_LOCAL_SIZE="8")
    rank = int(env["OMPI_COMM_WORLD_RANK"])
    if not (0 <= rank < 64 and int(env["OMPI_COMM_WORLD_SIZE"]) == 64 and
            int(env["OMPI_COMM_WORLD_LOCAL_RANK"]) == rank % 8 and int(env["OMPI_COMM_WORLD_LOCAL_SIZE"]) == 8 and
            socket.gethostname() == config["names"][rank//8]):
        raise RuntimeError("unexpected EP64 rank placement")
    if command == ["smoke"]:
        print("TILEXR_RANK",rank,socket.gethostname(), flush=True)
        return
    override, path, *arguments = command
    fields = json.loads(base64.urlsafe_b64decode(override))
    if fields.keys() - ALLOWED_ENV or Path(path).resolve() not in {COMMON/"inter_benchmark.py",COMMON/"cluster_bench.py"}:
        raise ValueError("expected the pinned TileXR worker")
    document = Path(arguments[-1]).resolve()
    if not document.is_relative_to(BASE/"results") or document.suffix != ".json":
        raise ValueError("expected a batch result manifest")
    env.update(fields, TILEXR_CLOCK_TRANSPORT="mte", TILEXR_UDMA_ATTACH_EXISTING_RA="1",
               TMPDIR=str(BASE/"tmp"), PYTHONDONTWRITEBYTECODE="1")
    shell = 'source /usr/local/Ascend/cann-9.2.0/set_env.sh >/dev/null 2>&1; exec python3 "$@"'
    if Path(path).resolve() == COMMON/"cluster_bench.py":
        path, arguments = str(Path(__file__).resolve()), ["cluster-worker", *arguments]
    os.execvpe("bash", ["bash","-c",shell,"tilexr",path,*arguments], env)


def cluster_worker(arguments):
    script = COMMON / "cluster_bench.py"
    rank = int(os.environ["OMPI_COMM_WORLD_RANK"])
    receipt = Path(arguments[-1]).parent / f"worker-{rank}.exit"
    sys.path.insert(0, str(COMMON))
    sys.argv = [str(script), *arguments]
    status = 1
    try:
        runpy.run_path(str(script), run_name="__main__")
        status = 0
    except SystemExit as exc:
        if exc.code is None:
            status = 0
        elif isinstance(exc.code, int):
            status = exc.code
        else:
            print(exc.code, file=sys.stderr, flush=True)
    finally:
        tmp = receipt.with_suffix(".tmp")
        tmp.write_text(str(status))
        tmp.replace(receipt)
    return 128 - status if status < 0 else status


def check_cluster_outputs(document):
    run = json.loads(document.read_text())
    directories = [Path(item["perf_dir"]) for item in run["cases"]] if "cases" in run else [document.parent]
    ranks = range(run["world"])
    pending = {path / f"rank-{rank}" / "stdout.log" for path in directories for rank in ranks}
    missing_ranks = set(ranks)
    deadline = time.monotonic() + 60
    while True:
        for rank in sorted(missing_ranks):
            receipt = document.parent / f"worker-{rank}.exit"
            try:
                status = int(receipt.read_text())
            except FileNotFoundError:
                continue
            if status:
                raise RuntimeError(f"cluster worker {rank} exited with status {status}")
            missing_ranks.remove(rank)
        pending = {path for path in pending if not path.is_file()}
        if not missing_ranks and not pending:
            return
        if time.monotonic() >= deadline:
            if not pending:
                # MPI succeeded and the upstream validator can verify the native output directly.
                return
            first = str(min(pending))
            raise RuntimeError(f"after MPI exit, missing worker exits={sorted(missing_ranks)}, "
                               f"missing rank logs={len(pending)}, first={first}")
        time.sleep(1)


def launch(command):
    config=placement()
    if config["flavor"] == "openmpi":
        prefix=[MPI,"--prefix","/usr/local/mpi","--hostfile",str(BASE/"mpi.hosts"),"-np","64",
                "--map-by","ppr:8:node","--rank-by","slot","--bind-to","none","--oversubscribe"]
    else:
        prefix=[MPI,"-launcher","ssh","-f",str(BASE/"hydra.hosts"),"-ppn","8","-n","64"]
    return subprocess.call([*prefix,"python3",str(Path(__file__).resolve()),"worker",*command],
                           env=dict(os.environ,OMPI_ALLOW_RUN_AS_ROOT="1",OMPI_ALLOW_RUN_AS_ROOT_CONFIRM="1"))


def main(argv):
    if argv[:1] == ["worker"]:
        worker(argv[1:])
        return 0
    if argv == ["smoke"]:
        return launch(["smoke"])
    if argv[argv.index("-np")+1] != "64" or Path(argv[argv.index("--hostfile")+1]).resolve()!=BASE/"mpi.hosts":
        raise ValueError("expected an eight-node EP64 launch")
    idx = next(i for i, val in enumerate(argv) if Path(val).name.startswith("python"))
    extra = dict(argv[j+1].split("=",1) for j in range(idx) if argv[j]=="-x")
    window = os.environ.get("TILEXR_CLOCK_DRIFT_WINDOW_US")
    if window is not None:
        extra["TILEXR_CLOCK_DRIFT_WINDOW_US"] = window
    encoded = base64.urlsafe_b64encode(json.dumps(extra).encode()).decode()
    command = argv[idx+1:]
    status = launch([encoded, *command])
    if not status and Path(command[0]).resolve() == COMMON / "cluster_bench.py":
        check_cluster_outputs(Path(command[-1]))
    return 128 - status if status < 0 else status


if __name__ == "__main__":
    if sys.argv[1:2] == ["cluster-worker"]:
        sys.exit(cluster_worker(sys.argv[2:]))
    sys.exit(main(sys.argv[1:]))
