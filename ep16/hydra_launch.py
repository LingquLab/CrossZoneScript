#!/usr/bin/env python3
"""Adapt this session's Hydra launcher to the EP16 runner's rank-worker interface."""

import json
import os
from pathlib import Path
import shlex
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
HOSTS = ("141.62.19.18", "141.62.19.63")
MPI = "/usr/local/mpich-4.1.3/bin/mpirun"
SSH_OPTIONS = ["-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes", "-o", "ConnectTimeout=6"]
SET_ENV = "/usr/local/Ascend/cann-9.2.0/set_env.sh"


def copy_inputs(meta_path):
    meta = json.loads(meta_path.read_text())
    files = [meta_path, Path(meta["routes"]), Path(meta["custom_order"])]
    groups = {}
    for path in files:
        path.relative_to(ROOT)
        groups.setdefault(path.parent, []).append(path)
    for parent, entries in groups.items():
        mkdir = shlex.join(["mkdir", "-p", str(parent)])
        subprocess.run(["ssh", *SSH_OPTIONS, HOSTS[1], mkdir], timeout=20, check=True)
        subprocess.run(["scp", "-q", *SSH_OPTIONS, *map(str, entries),
                        f"{HOSTS[1]}:{parent}/"], timeout=90, check=True)


def copy_results(path, rank_count):
    ranks = [f"rank-{rank}" for rank in range(rank_count // 2, rank_count)]
    command = shlex.join(["timeout", "130", "tar", "-C", str(path), "-cf", "-", "--", *ranks])
    with subprocess.Popen(["ssh", *SSH_OPTIONS, HOSTS[1], command], stdout=subprocess.PIPE) as peer:
        try:
            subprocess.run(["tar", "-C", str(path), "-xf", "-"], stdin=peer.stdout, timeout=150, check=True)
            if peer.wait(timeout=10):
                raise RuntimeError("copying remote rank results failed")
        finally:
            peer.stdout.close()
            if peer.poll() is None:
                peer.kill()


def worker(total, per_host, expected, command):
    rank, size = int(os.environ["PMI_RANK"]), int(os.environ["PMI_SIZE"])
    hostname = os.uname().nodename
    if size != total or not 0 <= rank < total or hostname != expected[rank // per_host]:
        raise RuntimeError(f"unexpected Hydra rank mapping: {rank=} {size=} {hostname=}")
    env = {
        **os.environ,
        "TILEXR_UDMA_ROOTINFO_PATH": str(ROOT / "udma-rootinfo-clos.json"),
        "OMPI_COMM_WORLD_RANK": str(rank),
        "OMPI_COMM_WORLD_SIZE": str(size),
        "OMPI_COMM_WORLD_LOCAL_RANK": str(rank % per_host),
        "OMPI_COMM_WORLD_LOCAL_SIZE": str(per_host),
    }
    if command == ["--verify"]:
        print(f"EP16_HYDRA_RANK {rank} {hostname}", flush=True)
        return 0
    script = 'source "$1" > /dev/null && shift && exec "$@"'
    os.execvpe("bash", ["bash", "-c", script, "--", SET_ENV, *command], env)


def launch(total, per_host, command):
    if total != 2 * per_host or per_host not in {1, 8}:
        raise ValueError("this launch requires one or eight processes on each of the two hosts")
    meta = Path(command[-1]) if "--rank-worker" in command else None
    if meta:
        copy_inputs(meta)
    names = json.loads((ROOT / "hostnames.json").read_text())
    mpi_hosts = ROOT / f"hydra-hosts-{per_host}"
    mpi_hosts.write_text("".join(f"{host}:{per_host}\n" for host in HOSTS), encoding="ascii")
    launcher = [MPI, "-f", str(mpi_hosts), "-launcher", "ssh", "-n", str(total),
                "python3", str(Path(__file__).resolve()), "--worker", str(total), str(per_host), *names, *command]
    result = subprocess.run(launcher)
    if meta:
        try:
            copy_results(meta.parent, total)
        except (RuntimeError, subprocess.SubprocessError):
            if not result.returncode:
                raise
    return result.returncode


def main(args):
    if args[:1] == ["--worker"]:
        return worker(int(args[1]), int(args[2]), args[3:5], args[5:])
    if args == ["--verify"]:
        return launch(16, 8, args)
    if (len(args) < 13 or args[0] != "--hostfile" or args[2:4] not in
            (["--map-by", "ppr:1:node"], ["--map-by", "ppr:8:node"])
            or args[4:9] != ["--rank-by", "slot", "--bind-to", "none", "-np"] or args[10] != "python3"):
        raise ValueError("unexpected EP16 launcher arguments")
    return launch(int(args[9]), int(args[3].split(":")[1]), args[10:])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
