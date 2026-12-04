#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""构建单 WQE 探针，在 Pod 索引 4–7 之间选择两台主机验证 READ/single。"""
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path
import re
import shlex
import sys
import time

from pod_common import connect, credentials
from pod_deploy_build import REMOTE, REVISION, ROOT, main as build
from pod_hccl_qualify import ENV, mpi_run
from pod_pair13 import measure_read, saved_output
from pod_stage_read_runtime import main as deploy

DEVICE_CANDIDATES = tuple(range(8))
HOST_CANDIDATES = {
    4: DEVICE_CANDIDATES,
    7: (1, 0, 2, 3, 4, 5, 6, 7),
    5: DEVICE_CANDIDATES,
}
PORT = 45948


def remote_json(client, script, *, cann=True):
    command = (ENV if cann else "") + "exec " + shlex.join(["timeout", "-k", "3", "25", "python3", "-c", script])
    stdin, out, err = client.exec_command("bash -c " + shlex.quote(command), timeout=35)
    stdin.close()
    raw, errors = out.read(24000), err.read(8192)
    code = out.channel.recv_exit_status()
    if code != 0 or errors:
        (ROOT / "read-remote-check.stdout.log").write_bytes(raw)
        (ROOT / "read-remote-check.stderr.log").write_bytes(errors)
        print(json.dumps({"remote_check_exit": code, "stderr_bytes": len(errors)}))
        raise RuntimeError("REMOTE_CHECK_FAILED")
    return json.loads(raw)


def occupancy(client, candidates):
    probe = r"""import json,os,re,subprocess
reports = []
for device in candidates:
    try:
        result = subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],
             capture_output=True,text=True,timeout=3,env={**os.environ,'LC_ALL':'C'})
    except subprocess.TimeoutExpired:
        reports.append({'device':device,'state':'indeterminate','timed_out':True})
        continue
    process = bool(re.search(r'Process id\s*:',result.stdout,re.I))
    matched = bool(re.search(r'^\s*NPU ID\s*:\s*' + str(device) + r'[ \t]*$',result.stdout,re.M))
    empty = 'No process in device.' in result.stdout
    state = 'indeterminate'
    if result.returncode == 0 and not result.stderr and matched:
        if process and not empty:
            state = 'busy'
        elif empty and not process:
            state = 'idle'
    reports.append({'device':device,'state':state,'query_exit':result.returncode,
                    'process_marker':process,'device_marker':matched,'empty_marker':empty,
                    'stderr_bytes':len(result.stderr.encode())})
    if state == 'idle':
        break
print(json.dumps(reports))
"""
    assert set(candidates) <= set(DEVICE_CANDIDATES)
    return remote_json(client, f"candidates = {tuple(candidates)!r}\n" + probe, cann=False)


def probe_host(index, client):
    candidates = HOST_CANDIDATES[index]
    try:
        reports = occupancy(client, candidates[:4])
        if reports[-1]["state"] != "idle":
            reports += occupancy(client, candidates[4:])
        print(json.dumps({"host_index": index, "occupancy": reports}))
        selected = reports[-1]
        return selected["device"] if selected["state"] == "idle" else None
    except Exception as exc:
        print(json.dumps({"host_index": index, "probe_error": type(exc).__name__}))
        return None


def select_hosts(open_clients):
    for index in HOST_CANDIDATES:
        try:
            open_clients[index] = connect(index)
        except Exception as exc:
            print(json.dumps({"host_index": index, "probe_error": type(exc).__name__}))
    if len(open_clients) < 2:
        raise RuntimeError("TWO_REACHABLE_POD_HOSTS_NOT_FOUND")

    deadline = time.monotonic() + 120
    with ThreadPoolExecutor(max_workers=len(open_clients)) as pool:
        while True:
            tasks = [(index, pool.submit(probe_host, index, client))
                     for index, client in open_clients.items()]
            available = [(index, task.result()) for index, task in tasks]
            pair = [(index, device) for index, device in available if device is not None][:2]
            if len(pair) == 2:
                indices, devices = zip(*pair)
                return indices, devices, [open_clients[index] for index in indices]
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(5, remaining))
    raise RuntimeError("TWO_IDLE_POD_HOSTS_NOT_FOUND")


def claim(name, data):
    with (ROOT / name).open("x", encoding="utf-8") as stream:
        json.dump(data, stream)


def main():
    logging.disable(logging.CRITICAL)
    ROOT.mkdir(parents=True, exist_ok=True)
    old = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(old / "urma-bench" / "ssh-deps"))
    open_clients = {}
    indices, devices = [], []
    stage, label = "previous_run", ""
    try:
        previous = ROOT.parent.parent / "67cab53c20a7e7430ed7249f84b2b65f03b338c7" / "pod4-7"
        failure = previous / "read-failure.json"
        if failure.is_file():
            record = json.loads(failure.read_text(encoding="utf-8"))
            print(json.dumps({"previous_stage": record.get("stage"),
                              "previous_status_codes": record.get("status_codes")}))
        if (previous / "read-attempt.json").exists():
            receipt = previous / "read-13-k4-single-summary.json"
            if not receipt.is_file() or not json.loads(receipt.read_text(encoding="utf-8"))["terminated"]:
                raise RuntimeError("PREVIOUS_MPI_TERMINATION_UNCONFIRMED")
        stage = "select_hosts"
        assert not (ROOT / "read-attempt.json").exists()
        indices, devices, clients = select_hosts(open_clients)
        inventory = credentials()[0]
        hosts = [inventory[index] for index in indices]
        print(json.dumps({"selected_host_indices": indices, "devices": devices}))
        stage = "build"
        if build(clients[0]):
            raise RuntimeError("CANDIDATE_BUILD_FAILED")
        stage = "deploy"
        if deploy(clients):
            raise RuntimeError("CANDIDATE_DEPLOY_FAILED")
        stage = "artifact_identity"
        identities = []
        for index, client in zip(indices, clients):
            stage = f"host{index}_artifact_identity"
            script = ("import json,hashlib,pathlib,os; "
                "r=pathlib.Path(" + repr(REMOTE) + "); "
                "s=json.loads((r/'build-summary.json').read_text()); "
                "assert s['revision']==" + repr(REVISION) + "; "
                "b=next(b for b in s['builds'] if b['profile']=='OFF'); "
                "assert all(hashlib.sha256((r/'install-off'/p).read_bytes()).hexdigest()==h for p,h in b['artifact_sha256'].items()); "
                "print(json.dumps({'artifacts_match':True,'revision':s['revision']}))")
            row = remote_json(client, script)
            identities.append({"host_index": index, **row})
        print(json.dumps({"prerequisites": identities}))
        stage = "read_plan_identity"
        plan = REMOTE + "/plans/read-1-k1-single.json"
        script = ("import hashlib,json,pathlib; "
                  "p=pathlib.Path(" + repr(plan) + "); "
                  "print(json.dumps({'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}))")
        first, second = (remote_json(client, script)["sha256"] for client in clients)
        assert first == second
        stage = "bootstrap_port"
        remote_json(clients[0], "import json,socket; s=socket.socket(); s.bind((" + repr(hosts[0]) +
                    f",{PORT})); s.close(); print(json.dumps({{'port_available':True}}))")
        stage = "device_occupancy"
        checks = [occupancy(client, (device,))[0] for client, device in zip(clients, devices)]
        print(json.dumps({"occupancy_before_launch": checks}))
        if any(row["state"] != "idle" for row in checks):
            raise RuntimeError("SELECTED_DEVICE_NO_LONGER_IDLE")
        claim("read-attempt.json", {"revision": REVISION, "hosts": indices, "devices": devices,
                                          "rows": 1, "k": 1, "submit": "single", "plan_sha256": first})
        stage, label = "read_execute", "read-1-k1-single"
        install = REMOTE + "/install-off"
        shell = ("export LD_LIBRARY_PATH=" + shlex.quote(install + "/lib") + ':"${LD_LIBRARY_PATH:-}"; '
                 "export TILEXR_COMM_ID=" + shlex.quote(f"{hosts[0]}:{PORT}") + "; "
                 "export URMA_BENCH_WARMUP=0 URMA_BENCH_REPEAT=1 "
                 "URMA_BENCH_ALIGN_START=0 TILEXR_UDMA_ATTACH_EXISTING_RA=1; "
                 f'case "$PMI_RANK" in 0) export URMA_BENCH_DEVICE={devices[0]};; '
                 f'1) export URMA_BENCH_DEVICE={devices[1]};; *) exit 3;; esac; exec ' +
                 shlex.join([install + "/bin/tilexr_urma_coalesce", plan]))
        mpi_run(clients, hosts, ["bash", "-c", shell], ROOT, label, 180, emit=False)
        stage = "read_validate"
        result = measure_read(ROOT, label, 1, 1, "single", 1)
        result['host_indices'] = indices
        result['devices'] = devices
        (ROOT / "read-result.json").write_text(json.dumps(result))
        print(json.dumps(result))
        return 0
    except Exception as exc:
        text = saved_output(ROOT, label) if label else ''
        result = {"status": "FAIL", "stage": stage, "error_type": type(exc).__name__, "revision": REVISION,
                  "host_indices": indices, "status_codes": re.findall(r'status=(-?\d+)', text)[-12:],
                  "payload_guard_validated": False}
        (ROOT / "read-failure.json").write_text(json.dumps(result))
        print(json.dumps(result))
        return 2
    finally:
        for client in open_clients.values():
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
