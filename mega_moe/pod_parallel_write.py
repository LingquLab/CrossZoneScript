#!/usr/bin/env python3
"""在独立 Pod 主机上构建并核对固定版本的 WRITE、SQ 回绕及水位。"""
import hashlib
import importlib.util
import json
import logging
from pathlib import Path
import re
import shlex
import subprocess
import sys

from pod_common import connect, credentials
from pod_deploy_build import main as build, REMOTE, REVISION
from pod_hccl_qualify import mpi_run
from pod_pair13 import remote_json

ROOT = Path.cwd() / "urma-bench" / REVISION


def setup_ssh():
    deps = ROOT.parent / "ssh-deps"
    deps.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(deps))
    if importlib.util.find_spec("paramiko") is not None:
        return
    install = [sys.executable, "-m", "pip", "--isolated", "install", "--disable-pip-version-check",
               "--no-input", "--no-cache-dir", "--target", str(deps), "--index-url", "https://pypi.org/simple",
               "--trusted-host", "pypi.org", "--trusted-host", "files.pythonhosted.org",
               "--timeout", "20", "--retries", "0", "paramiko"]
    with (ROOT / "ssh-install.log").open("wb") as log:
        subprocess.run(install, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=120)


def idle_device(client):
    return remote_json(client, """
import json, subprocess
for device in range(8):
    p = subprocess.run(["npu-smi", "info", "-t", "proc-mem", "-i", str(device)],
                       capture_output=True, text=True, timeout=3)
    if p.returncode == 0 and "No process in device." in p.stdout and "Process id" not in p.stdout:
        print(json.dumps({"idle": device}))
        break
else:
    print(json.dumps({"idle": None}))
""")["idle"]


def remote_exec(client, command, seconds):
    stdin, out, err = client.exec_command("timeout -k 5 " + str(seconds) + " " +
                                          shlex.join(command), timeout=seconds + 10)
    stdin.close()
    output, errors = out.read(65537), err.read(8193)
    if out.channel.recv_exit_status() != 0:
        (ROOT / "write-remote-failure.log").write_bytes(output + errors)
        raise RuntimeError("REMOTE_COMMAND_FAILED")
    return output


def deploy(clients):
    plan = str(Path(REMOTE).as_posix()) + "/source/tools/urma_coalesce_bench/plan.py"
    script = """
import json, pathlib, subprocess, sys
root = pathlib.Path(sys.argv[1])
plans = root / "plans"
plans.mkdir(exist_ok=True)
for rows in (13, 17531):
    counts = plans / f"write-{rows}.counts.json"
    counts.write_text(json.dumps([[0, 0], [rows, 0]]))
    for mode in ("single", "batch", "coalesce"):
        plan = plans / f"write-{rows}-k4-{mode}.json"
        subprocess.run(["python3", sys.argv[2], "--rank-counts", str(counts),
                        "--ranks-per-node", "1", "--direction", "write", "--k", "4",
                        "--groups-per-db", "1", "--submit", mode, "--output", str(plan)], check=True)
subprocess.run(["tar", "-czf", str(root / "write-runtime.tar.gz"), "-C", str(root),
                "install-off", "plans", "build-summary.json"], check=True)
"""
    remote_exec(clients[0], ["python3", "-c", script, REMOTE, plan], 90)
    archive = ROOT / "write-runtime.tar.gz"
    with clients[0].open_sftp() as sftp:
        sftp.get(REMOTE + "/write-runtime.tar.gz", str(archive))
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    with clients[1].open_sftp() as sftp:
        try:
            sftp.mkdir(REMOTE, mode=0o700)
        except OSError:
            sftp.stat(REMOTE)
        sftp.put(str(archive), REMOTE + "/write-runtime.tar.gz")
    verify_archive = """
import hashlib, pathlib, subprocess, sys
root = pathlib.Path(sys.argv[1])
archive = root / "write-runtime.tar.gz"
assert hashlib.sha256(archive.read_bytes()).hexdigest() == sys.argv[2]
subprocess.run(["tar", "-xzf", str(archive), "-C", str(root)], check=True)
"""
    remote_exec(clients[1], ["python3", "-c", verify_archive, REMOTE, digest], 60)
    verify_artifacts = """
import hashlib, json, pathlib
root = pathlib.Path(%r)
report = json.loads((root / "build-summary.json").read_text())
assert report["revision"] == %r and report["status"] == "PASS"
for name, value in report["builds"][0]["artifact_sha256"].items():
    assert hashlib.sha256((root / "install-off" / name).read_bytes()).hexdigest() == value
print(json.dumps({"artifacts_match": True}))
""" % (REMOTE, REVISION)
    for client in clients:
        assert remote_json(client, verify_artifacts)["artifacts_match"]


def run_case(clients, hosts, devices, rows, mode, port):
    label = f"parallel-write-{rows}-k4-{mode}"
    # Hydra 把同一命令交给两 rank，按 PMI_RANK 映射各自已确认空闲的设备。
    install = REMOTE + "/install-off"
    shell = (
        "export LD_LIBRARY_PATH=" + shlex.quote(install + "/lib") + ':"${LD_LIBRARY_PATH:-}"; '
        + "export TILEXR_COMM_ID=" + shlex.quote(hosts[0] + ":" + str(port)) + "; "
        + "export URMA_BENCH_WARMUP=3 URMA_BENCH_REPEAT=5 URMA_BENCH_ALIGN_START=0 "
          "TILEXR_UDMA_ATTACH_EXISTING_RA=1; "
        + f'case "$PMI_RANK" in 0) export URMA_BENCH_DEVICE={devices[0]};; '
          f'1) export URMA_BENCH_DEVICE={devices[1]};; *) exit 3;; esac; '
        + "exec " + shlex.join([install + "/bin/tilexr_urma_coalesce", REMOTE + "/plans/" +
                                f"write-{rows}-k4-{mode}.json"]))
    result = mpi_run(clients, hosts, ["bash", "-c", shell], ROOT, label, 150, emit=False)
    text = result["output"]
    samples = [json.loads(row) for row in re.findall(r"URMA_BENCH_SAMPLE (\{[^\n]+\})", text)]
    totals = [json.loads(row) for row in re.findall(r"URMA_BENCH_TOTAL (\{[^\n]+\})", text)]
    active = [s for s in samples if s["rows"]]
    assert len(samples) == 10 and len(active) == len(totals) == 5
    assert all(not s["aligned"] for s in samples)
    expected = (rows if mode != "coalesce" else (rows + 3) // 4,
                rows if mode == "single" else (rows + 3) // 4,
                (rows + 1023) // 1024)
    assert all((s["wqes"], s["doorbells"], s["cqes"]) == expected and s["rows"] == rows for s in active)
    assert all(t["cross_node_bytes"] == rows * 10240 for t in totals)
    timing = sorted(s["elapsed_ns"] for s in active)
    return {"rows": rows, "mode": mode, "expected_wqe_db_cqe": expected, "samples": len(active),
            "data_and_guards": "PASS", "active_rank_p50_ns": timing[len(timing) // 2]}


def main():
    logging.disable(logging.CRITICAL)
    ROOT.mkdir(parents=True, exist_ok=True)
    clients, cases = [], []
    stage = "ssh_client"
    try:
        setup_ssh()
        stage = "find_disjoint_idle_hosts"
        all_hosts, _, _ = credentials()
        indices, devices = [], []
        for index in range(2, len(all_hosts)):
            client = None
            try:
                client = connect(index)
                device = idle_device(client)
                if device is None:
                    continue
                clients.append(client)
                client = None
                indices.append(index)
                devices.append(device)
                if len(clients) == 2:
                    break
            except Exception as exc:
                print(json.dumps({"host_index": index, "availability": type(exc).__name__}))
            finally:
                if client is not None:
                    client.close()
        assert len(clients) == 2
        hosts = [all_hosts[index] for index in indices]
        print(json.dumps({"chosen_host_indices": indices, "devices": devices, "revision": REVISION}))
        stage = "build_candidate"
        assert build(indices[0]) == 0
        stage = "deploy_verified_runtime"
        deploy(clients)
        for rows in (13, 17531):
            for mode in ("single", "batch", "coalesce"):
                stage = f"write_{rows}_{mode}_device_occupancy"
                for client, device in zip(clients, devices):
                    assert remote_json(client, """
import json, subprocess
p = subprocess.run(["npu-smi", "info", "-t", "proc-mem", "-i", "%d"],
                   capture_output=True, text=True, timeout=5)
print(json.dumps({"idle": p.returncode == 0 and "No process in device." in p.stdout}))
""" % device)["idle"]
                stage = f"write_{rows}_{mode}_execute"
                result = run_case(clients, hosts, devices, rows, mode, 45860 + 3 * len(cases))
                cases.append(result)
                print(json.dumps(result))
                (ROOT / "parallel-write-cases.json").write_text(json.dumps(cases), encoding="utf-8")
        return 0
    except Exception as exc:
        report = {"revision": REVISION, "stage": stage, "error_type": type(exc).__name__, "cases": cases}
        (ROOT / "parallel-write-failure.json").write_text(json.dumps(report), encoding="utf-8")
        print(json.dumps(report))
        return 2
    finally:
        for client in clients:
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
