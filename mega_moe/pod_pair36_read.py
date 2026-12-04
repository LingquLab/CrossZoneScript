#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""构建 SIMT launch 对照，在 3、6 号主机验证 READ/single。"""
import json
import logging
from pathlib import Path
import re
import shlex
import sys
import time

from pod_common import connect, credentials
from pod_deploy_build import REMOTE, REVISION, main as build
from pod_hccl_qualify import ENV, mpi_run
from pod_pair13 import measure_read, saved_output
from pod_stage_read_runtime import main as deploy

ROOT = Path.cwd() / "urma-bench" / REVISION
INDICES = (3, 6)
DEVICE_CANDIDATES = (4, 5, 6, 7)
PORT = 45946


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


def select_devices(clients):
    deadline = time.monotonic() + 120
    while True:
        reports = [occupancy(client, DEVICE_CANDIDATES) for client in clients]
        print(json.dumps({"occupancy": [{"host_index": index, "devices": rows}
                                        for index, rows in zip(INDICES, reports)]}))
        if all(rows[-1]["state"] == "idle" for rows in reports):
            devices = [rows[-1]["device"] for rows in reports]
            confirmed = [occupancy(client, (device,))[0] for client, device in zip(clients, devices)]
            print(json.dumps({"occupancy_before_launch": confirmed}))
            if all(row["state"] == "idle" for row in confirmed):
                return devices
        if time.monotonic() >= deadline:
            raise RuntimeError("NO_CONFIRMED_IDLE_DEVICE")
        time.sleep(5)


def claim(name, data):
    with (ROOT / name).open("x", encoding="utf-8") as stream:
        json.dump(data, stream)


def main():
    logging.disable(logging.CRITICAL)
    ROOT.mkdir(parents=True, exist_ok=True)
    old = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(old / "urma-bench" / "ssh-deps"))
    clients = []
    stage, label = "connect_host3", ""
    try:
        hosts = [credentials()[0][i] for i in INDICES]
        clients.append(connect(INDICES[0]))
        stage = "build"
        receipt = ROOT / "host0-build.stdout.json"
        if receipt.is_file():
            previous = json.loads(receipt.read_text(encoding="utf-8"))
            if previous.get("status") != "PASS" or previous.get("revision") != REVISION:
                raise RuntimeError("PREVIOUS_BUILD_REQUIRES_DIAGNOSIS")
        elif build(clients[0]):
            raise RuntimeError("CANDIDATE_BUILD_FAILED")
        stage = "connect_host6"
        clients.append(connect(INDICES[1]))
        stage = "deploy"
        if deploy(clients):
            raise RuntimeError("CANDIDATE_DEPLOY_FAILED")
        stage = "artifact_identity"
        identities = []
        for index, client in zip(INDICES, clients):
            stage = f"host{index}_artifact_identity"
            script = ("import json,hashlib,pathlib,os; "
                "r=pathlib.Path(" + repr(REMOTE) + "); "
                "s=json.loads((r/'build-summary.json').read_text()); "
                "assert s['revision']==" + repr(REVISION) + "; "
                "b=next(b for b in s['builds'] if b['profile']=='OFF'); "
                "assert all(hashlib.sha256((r/'install-off'/p).read_bytes()).hexdigest()==h for p,h in b['artifact_sha256'].items()); "
                "print(json.dumps({'artifacts_match':True,'revision':s['revision'],'devices':[0]}))")
            row = remote_json(client, script)
            identities.append({"host_index": index, **row})
        print(json.dumps({"prerequisites": identities}))
        stage = "read_plan_identity"
        plan = REMOTE + "/plans/read-13-k4-single.json"
        script = ("import hashlib,json,pathlib; "
                  "p=pathlib.Path(" + repr(plan) + "); "
                  "print(json.dumps({'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}))")
        first, second = (remote_json(client, script)["sha256"] for client in clients)
        assert first == second
        stage = "bootstrap_port"
        remote_json(clients[0], "import json,socket; s=socket.socket(); s.bind((" + repr(hosts[0]) +
                    f",{PORT})); s.close(); print(json.dumps({{'port_available':True}}))")
        stage = "device_occupancy"
        devices = select_devices(clients)
        claim("pair36-read-attempt.json", {"revision": REVISION, "hosts": INDICES, "devices": devices,
                                          "rows": 13, "k": 4, "submit": "single", "plan_sha256": first,
                                          "local_memory_bytes": 128 * 1024})
        stage, label = "read_execute", "pair36-read-13-k4-single"
        install = REMOTE + "/install-off"
        shell = ("export LD_LIBRARY_PATH=" + shlex.quote(install + "/lib") + ':"${LD_LIBRARY_PATH:-}"; '
                 "export TILEXR_COMM_ID=" + shlex.quote(f"{hosts[0]}:{PORT}") + "; "
                 "export URMA_BENCH_WARMUP=3 URMA_BENCH_REPEAT=5 "
                 "URMA_BENCH_ALIGN_START=0 TILEXR_UDMA_ATTACH_EXISTING_RA=1; "
                 f'case "$PMI_RANK" in 0) export URMA_BENCH_DEVICE={devices[0]};; '
                 f'1) export URMA_BENCH_DEVICE={devices[1]};; *) exit 3;; esac; exec ' +
                 shlex.join([install + "/bin/tilexr_urma_coalesce", plan]))
        mpi_run(clients, hosts, ["bash", "-c", shell], ROOT, label, 180, emit=False)
        stage = "read_validate"
        result = measure_read(ROOT, label, 13, 4, "single", 5)
        result['host_indices'] = INDICES
        result['devices'] = devices
        result['local_memory_bytes'] = 128 * 1024
        (ROOT / "pair36-read-result.json").write_text(json.dumps(result))
        print(json.dumps(result))
        return 0
    except Exception as exc:
        text = saved_output(ROOT, label) if label else ''
        result = {"status": "FAIL", "stage": stage, "error_type": type(exc).__name__, "revision": REVISION,
                  "host_indices": INDICES, "status_codes": re.findall(r'status=(-?\d+)', text)[-12:],
                  "payload_guard_validated": False}
        (ROOT / "pair36-read-failure.json").write_text(json.dumps(result))
        print(json.dumps(result))
        return 2
    finally:
        for client in clients:
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
