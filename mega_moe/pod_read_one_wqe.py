#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""复用 Pod 4、7 已部署的单 WQE 探针，确认两卡空闲后验证 READ/single。"""
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path
import re
import shlex
import sys
import time

from pod_common import connect, credentials
from pod_deploy_build import REMOTE, REVISION, ROOT
from pod_hccl_qualify import ENV, mpi_run
from pod_pair13 import measure_read, saved_output

DEVICE_CANDIDATES = tuple(range(8))
HOST_CANDIDATES = {
    4: DEVICE_CANDIDATES,
    7: (1, 0, 2, 3, 4, 5, 6, 7),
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


def select_devices(indices, clients):
    deadline = time.monotonic() + 120
    with ThreadPoolExecutor(max_workers=2) as pool:
        while True:
            tasks = [pool.submit(probe_host, index, client) for index, client in zip(indices, clients)]
            devices = [task.result() for task in tasks]
            if all(device is not None for device in devices):
                checks = [pool.submit(occupancy, client, (device,))
                          for client, device in zip(clients, devices)]
                reports = [check.result()[0] for check in checks]
                print(json.dumps({"occupancy_before_launch": reports}))
                if all(report["state"] == "idle" for report in reports):
                    return devices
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
    clients = []
    indices = tuple(HOST_CANDIDATES)
    stage, label = "reuse_verified_deploy", ""
    try:
        assert not (ROOT / "read-attempt.json").exists()
        build = json.loads((ROOT / "host0-build.stdout.json").read_text(encoding="utf-8"))
        verified = json.loads((ROOT / "runtime-verify.stdout.json").read_text(encoding="utf-8"))
        assert all(record["revision"] == REVISION and record["status"] == "PASS"
                   for record in (build, verified))
        expected = next(row["artifact_sha256"] for row in build["builds"] if row["profile"] == "OFF")
        inventory = credentials()[0]
        hosts = [inventory[index] for index in indices]
        for index in indices:
            stage = f"host{index}_connect"
            clients.append(connect(index))
        identities = []
        for index, client in zip(indices, clients):
            stage = f"host{index}_artifact_identity"
            script = ("import json,hashlib,pathlib,os; "
                "r=pathlib.Path(" + repr(REMOTE) + "); "
                "s=json.loads((r/'build-summary.json').read_text()); "
                "assert s['revision']==" + repr(REVISION) + "; "
                "b=next(b for b in s['builds'] if b['profile']=='OFF'); "
                "assert b['artifact_sha256']==" + repr(expected) + "; "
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
        devices = select_devices(indices, clients)
        print(json.dumps({"selected_host_indices": indices, "devices": devices}))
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
        for client in clients:
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
