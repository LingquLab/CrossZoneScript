"""Run the user-supplied BS32 FP8 command without changing its control backend."""
import argparse
import json
import os
import re
import resource
import signal
import socket
import subprocess

from remote_prepare import BASE, REPO, SHA, head

RUN_NAME = "ubx_bs32_ep32_baseline_perf_03"
RUN = BASE / "results" / RUN_NAME
PYTHON = BASE / ".venv/bin/python"


def preflight():
    assert head(REPO) == SHA
    subprocess.run(["git", "diff", "--exit-code", "--ignore-submodules=untracked", "HEAD"], cwd=REPO, capture_output=True, check=True, timeout=20)
    status = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, timeout=30, check=True)
    (BASE / "baseline-perf-pretest-npu.log").write_text(status.stdout)
    idle = sorted({int(value) for value in re.findall(r"No running processes found in NPU\s+(\d+)", status.stdout)})
    assert idle == list(range(16)), "test devices occupied; stop"
    for port in (19090, 19091):
        with socket.socket() as probe:
            probe.bind(("0.0.0.0", port))
    assert not RUN.exists() and not (BASE / "baseline-perf-test-receipt.json").exists(), "attempt exists; do not replay"
    return {"ready": True, "revision": SHA, "idle_npu_ids": idle, "ports_available": [19090, 19091]}


def test(node):
    preflight()
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft < 65536:
        assert hard == resource.RLIM_INFINITY or hard >= 65536
        resource.setrlimit(resource.RLIMIT_NOFILE, (65536, hard))
    environment = dict(os.environ)
    environment.update(ASCEND_RT_VISIBLE_DEVICES=",".join(map(str, range(16))), DEEPEP_LL_BACKEND="rdma", NODE_RANK=str(node), MASTER_ADDR="90.90.93.83", PYTHONDONTWRITEBYTECODE="1")
    for name in ("RANK", "WORLD_SIZE", "LOCAL_RANK", "LOCAL_WORLD_SIZE", "TORCHELASTIC_RUN_ID", "PYTHONPATH", "SHMEM_ROOT"):
        environment.pop(name, None)
    environment["PATH"] = str(PYTHON.parent) + os.pathsep + environment.get("PATH", "")
    command = [str(PYTHON), str(REPO / "tests/elastic/test_ep_low_latency.py"), "--backend", "rdma", "--num-nodes", "2", "--num-processes", "16", "--node-rank", str(node), "--master-addr", "90.90.93.83", "--master-port", "19090", "--shmem-ip-port", "tcp://90.90.93.83:19091", "--num-tokens", "32", "--num-max-tokens-per-rank", "32", "--hidden", "3584", "--num-topk", "8", "--num-experts", "384", "--dtype", "fp8", "--fp8-scale-dtype", "int32", "--route", "normal", "--seed", "20261128", "--do-cpu-sync", "0", "--correctness-repeats", "1", "--dispatch-only", "--warmup", "10", "--num-iters", "100", "--perf-tail", "50", "--run-name", RUN_NAME, "--output-dir", str(RUN.parent)]
    assert "--dispatch-only" in command and "--skip-perf-test" not in command and "--skip-check" not in command
    receipt = {"revision": SHA, "node_rank": node, "command": command, "run_directory": str(RUN)}
    with (BASE / "baseline-perf-test.stdout").open("wb") as out, (BASE / "baseline-perf-test.stderr").open("wb") as err:
        process = subprocess.Popen(command, cwd=BASE, env=environment, stdout=out, stderr=err, start_new_session=True)
        receipt["launcher_pid"] = process.pid
        (BASE / "baseline-perf-test-receipt.json").write_text(json.dumps(receipt))
        try:
            receipt["exit_code"] = process.wait(timeout=900)
        except subprocess.TimeoutExpired:
            receipt["timed_out"] = True
            try:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=20)
            receipt["exit_code"] = process.returncode
    (BASE / "baseline-perf-test-result.json").write_text(json.dumps(receipt))
    assert receipt["exit_code"] == 0 and not receipt.get("timed_out"), "baseline test failed; inspect saved receipt and error evidence"
    audits = sorted(RUN.glob("loaded_rank_*.json"))
    assert len(audits) == 16, "local-rank audit incomplete"
    report = {"node_rank": node, "revision": SHA, "exit_code": 0, "local_rank_audits": len(audits), "run_directory": str(RUN), "performance_tested": True, "do_cpu_sync": False}
    if node == 0:
        summary = json.loads((RUN / "summary.json").read_text())
        assert summary["status"] == "completed" and summary["world_size"] == 32
        assert summary["case_count"] == 1 and summary["result_count"] == 1
        results = summary["results"]
        assert all(case["config"]["do_cpu_sync"] is False for case in results)
        assert all(case["correctness"] == "passed" and case["tested_operations"] == ["dispatch"] and "combine" not in case for case in results)
        for case in results:
            perf = case['dispatch']
            assert perf['measurement'] == 'kernel_duration_us'
            assert len(perf['ranks']) == 32
            assert all(len(rank['kernel_us']) == 100 for rank in perf['ranks'])
            assert perf['perf_tail'] == 50 and perf['kernel_samples'] == 1600
            assert perf['mean_kernel_us'] > 0 and perf['max_rank_mean_kernel_us'] > 0
        report['dispatch_timing'] = [{key: value for key, value in case['dispatch'].items() if key != 'ranks'} for case in results]
        report['sampling'] = {'warmup': 10, 'iterations_per_rank': 100, 'statistics_tail_per_rank': 50}
        report.update(world_size=32, cases=[{"correctness": case["correctness"], "tested_operations": case["tested_operations"], "config": case["config"], "comparison": case.get("comparison")} for case in results])
    print(json.dumps(report), flush=True)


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
