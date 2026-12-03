#!/usr/bin/env python3
"""Run the matched EP16 matrix against a server-dedup integration binary."""

import importlib.util
import json
from pathlib import Path
import runpy
import sys
import tempfile

import run_suite

ROOT = Path(__file__).resolve().parent
CURRENT = ROOT.with_name("ep16-deploy-c2f5bbe4e6")
CURRENT_SUITE = CURRENT / "source/tests/moonep_combine_ht/perf_suite"
CLUSTER_BENCH = CURRENT_SUITE / "common/cluster_bench.py"
LEGACY_BENCH = ROOT / "source/tests/moonep_combine_ht/perf_suite/common/cluster_bench.py"
LEGACY_UNSUPPORTED = {
    "input_staging", "actual_input_rows", "dedup", "ep_group_size",
    "intra_clos_percent", "inter_gather_cores", "gather_visit_policy",
}


def load_legacy():
    spec = importlib.util.spec_from_file_location("legacy_cluster_bench", LEGACY_BENCH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    module.WORLD = 16
    return module


def run_rank(meta_file):
    payload = json.loads(meta_file.read_text())
    config = payload["case"]["config"]
    for key in LEGACY_UNSUPPORTED:
        config.pop(key)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=meta_file.parent, delete=False) as stream:
        json.dump(payload, stream)
        path = Path(stream.name)
    try:
        return load_legacy().run_rank(path)
    finally:
        path.unlink()


def compare():
    sys.path[:0] = [str(CLUSTER_BENCH.parent), str(CURRENT_SUITE.parent)]
    import cluster_bench
    import profile_trace

    legacy = load_legacy()
    cluster_bench.KERNELS.update(legacy.KERNELS)
    if legacy.KERNELS["pipeline"].startswith("tilexr_moonep_"):
        profile_trace.GATHER_SOURCE = profile_trace.GATEWAY_SOURCE = (
            "src/moonep/combine_ht/kernels/combine_ht_kernel.h"
        )
        for field in ("FINAL_SOURCE", "SEND_SOURCE", "RETURN_SOURCE"):
            setattr(profile_trace, field, getattr(profile_trace, field).replace("combine_ht/kernels/", "combine_ht/"))
    mpi_command = cluster_bench.mpi_command
    entry = str(Path(__file__).resolve())

    def use_legacy_worker(*args):
        command = mpi_command(*args)
        command[-1] = entry
        return command

    def read_legacy(directory, rank, world, mode, case, iterations):
        if world != legacy.WORLD:
            raise ValueError("legacy comparison requires 16 ranks")
        samples = legacy.read_rank(directory, rank, mode, case, iterations)
        for line in (directory / "stdout.log").read_text(errors="replace").splitlines():
            if line.startswith(f"world={world} rank={rank} mode={mode} "):
                fields = dict(field.split("=", 1) for field in line.split())
                if int(fields["B"]) != case["launch_blocks"] or int(fields["F"]) != case["effective_final_blocks"] or (
                    int(fields["final_reduce_pipeline"]) != case["config"]["final_reduce_pipeline"]
                ):
                    raise ValueError(f"legacy launch allocation differs from the configured case: {directory}")
        return {index: {"acl_us": elapsed, "final_io_bytes": final_io}
                for index, (elapsed, final_io) in samples.items()}

    cluster_bench.mpi_command = use_legacy_worker
    cluster_bench.read_rank = read_legacy
    cluster_bench.main("EP16")


def main():
    if sys.argv[1:] == ["--suite"]:
        run_suite.BENCHMARK = Path(__file__).resolve()
        run_suite.REVISION = (ROOT / "revision.txt").read_text().strip()
        return run_suite.main(routes=ROOT / "routes.u8")
    if sys.argv[1:2] == ["--idle-worker"]:
        runpy.run_path(str(CLUSTER_BENCH), run_name="__main__")
        return 0
    if sys.argv[1:2] == ["--rank-worker"]:
        return run_rank(Path(sys.argv[2]))
    compare()
    return 0


if __name__ == "__main__":
    sys.exit(main())
