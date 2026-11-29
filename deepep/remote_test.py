"""Run only the repository LL RDMA dispatch test, on a task-owned process group."""
import argparse
import json
import os
import pathlib
import re
import resource
import signal
import socket
import subprocess

from remote_prepare import BASE, REPO, SHA, head

GROUP_BACKEND = os.environ.get("DEEPEP_TEST_GROUP_BACKEND", "tcpstore")
ATTEMPT = os.environ.get("DEEPEP_TEST_ATTEMPT", "001")
assert (GROUP_BACKEND, ATTEMPT) in (("tcpstore", "001"), ("gloo", "002"), ("hccl", "003"))
PREFIX = {"tcpstore": "dispatch-test", "gloo": "dispatch-gloo-test", "hccl": "dispatch-hccl-test"}[GROUP_BACKEND]
RUN = BASE / ("results/ep32-dispatch-" + ATTEMPT + "/bf16-b16")
MASTER_PORT = 39271
SHMEM_PORT = 39272


def preflight():
    assert head(REPO) == SHA
    subprocess.run(["git", "diff", "--exit-code", "--ignore-submodules=untracked", "HEAD"], cwd=REPO, capture_output=True, check=True, timeout=20)
    status = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=30, check=True)
    (BASE / "pretest-npu-status.log").write_text(status.stdout)
    idle = {int(value) for value in re.findall(r"No running processes found in NPU\s+(\d+)", status.stdout)}
    assert idle == set(range(16)), "all 16 test devices must have no running processes"
    for port in (MASTER_PORT, SHMEM_PORT):
        with socket.socket() as probe:
            probe.bind(("0.0.0.0", port))
    assert not RUN.exists(), "test run directory exists; inspect the previous run before starting another"
    assert not (BASE / (PREFIX + "-receipt.json")).exists(), "an attempt receipt already exists; do not replay"
    return {"ready": True, "revision": SHA, "group_backend": GROUP_BACKEND, "idle_npu_ids": sorted(idle), "ports_available": [MASTER_PORT, SHMEM_PORT]}


def test(node):
    preflight()
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft < 65536:
        assert hard == resource.RLIM_INFINITY or hard >= 65536
        resource.setrlimit(resource.RLIMIT_NOFILE, (65536, hard))
    environment = dict(os.environ)
    environment.update(ASCEND_RT_VISIBLE_DEVICES=",".join(map(str, range(16))), DEEPEP_LL_BACKEND="rdma", DEEPEP_SHMEM_ENDPOINT="tcp://90.90.93.83:" + str(SHMEM_PORT), PYTHONDONTWRITEBYTECODE="1", MASTER_ADDR="90.90.93.83", MASTER_PORT=str(MASTER_PORT))
    environment.pop("PYTHONPATH", None)
    environment.pop("SHMEM_ROOT", None)
    if GROUP_BACKEND == "gloo":
        peer = "90.90.93.86" if node == 0 else "90.90.93.83"
        route = subprocess.check_output(["ip", "route", "get", peer], text=True, timeout=10).split()
        assert "dev" in route
        environment["GLOO_SOCKET_IFNAME"] = route[route.index("dev") + 1]
    python = BASE / ".venv/bin/python"
    environment["PATH"] = str(python.parent) + os.pathsep + environment.get("PATH", "")
    command = [str(python), "-m", "torch.distributed.run", "--nnodes=2", "--nproc-per-node=16", "--node-rank=" + str(node), "--master-addr=90.90.93.83", "--master-port=" + str(MASTER_PORT), "--max-restarts=0", str(REPO / "tests/elastic/test_ep_low_latency.py"), "--backend", "rdma", "--dispatch-only", "--num-processes", "16", "--num-nodes", "2", "--num-tokens", "16", "--hidden", "7168", "--num-topk", "8", "--num-experts", "128", "--dtype", "bf16", "--do-cpu-sync", "1", "--correctness-repeats", "3", "--warmup", "10", "--num-iters", "100", "--num-cpu-timeout-secs", "180", "--output-dir", str(RUN.parent), "--run-name", RUN.name]
    assert "--dispatch-only" in command and "--skip-check" not in command
    command.extend(["--group-backend", GROUP_BACKEND])
    report = {"node_rank": node, "revision": SHA, "command": command, "run_directory": str(RUN)}
    with (BASE / (PREFIX + ".stdout")).open("wb") as out, (BASE / (PREFIX + ".stderr")).open("wb") as err:
        process = subprocess.Popen(command, cwd=BASE, env=environment, stdout=out, stderr=err, start_new_session=True)
        report["launcher_pid"] = process.pid
        (BASE / (PREFIX + "-receipt.json")).write_text(json.dumps(report))
        try:
            report["exit_code"] = process.wait(timeout=1200)
        except subprocess.TimeoutExpired:
            report["timed_out"] = True
            # This group belongs only to the foreground launcher just created above.
            try:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=20)
            report["exit_code"] = process.returncode
    (BASE / (PREFIX + "-result.json")).write_text(json.dumps(report))
    assert report["exit_code"] == 0 and not report.get("timed_out"), "RDMA dispatch-only test failed; inspect saved result and logs"
    audit = sorted(RUN.glob("loaded_rank_*.json"))
    assert len(audit) == 16, "missing local-rank library audits"
    summary = {"node_rank": node, "revision": SHA, "group_backend": GROUP_BACKEND, "exit_code": 0, "audited_local_ranks": len(audit), "run_directory": str(RUN)}
    if node == 0:
        result = json.loads((RUN / "summary.json").read_text())
        assert result["status"] == "completed" and result["world_size"] == 32
        assert result["case_count"] == 1 and result["result_count"] == 1
        cases = []
        for case in result["results"]:
            assert case["tested_operations"] == ["dispatch"] and case["correctness"] == "passed"
            assert "combine" not in case
            performance = case["dispatch"]
            cases.append({"config": case["config"], "correctness": case["correctness"], "tested_operations": case["tested_operations"], "kernel": performance["kernel"], "kernel_samples": performance["kernel_samples"], "mean_kernel_us": performance["mean_kernel_us"], "max_rank_mean_kernel_us": performance["max_rank_mean_kernel_us"], "p99_kernel_us": performance["p99_kernel_us"]})
        summary.update(world_size=32, cases=cases)
    print(json.dumps(summary), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("preflight", "test"))
    parser.add_argument("--node", type=int, choices=(0, 1))
    args = parser.parse_args()
    if args.mode == "preflight":
        print(json.dumps(preflight()), flush=True)
    else:
        assert args.node is not None
        test(args.node)
