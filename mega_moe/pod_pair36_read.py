#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""复用已确认的 HCCL 资格，在 3、6 号主机运行原版 READ/single。"""
import hashlib
import json
import logging
from pathlib import Path
import re
import shlex
import sys
import time

from pod_common import connect, credentials
from pod_deploy_build import REMOTE, REVISION
from pod_hccl_qualify import ENV, mpi_run
from pod_pair13 import measure_read, saved_output

ROOT = Path.cwd() / "urma-bench" / REVISION
INDICES = (3, 6)


def remote_json(client, script):
    command = ENV + "exec " + shlex.join(["timeout", "-k", "3", "25", "python3", "-c", script])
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


def wait_for_idle(clients, evidence):
    probe = r'''import json,re,subprocess
p = subprocess.run(['npu-smi','info','-t','proc-mem','-i','0'], capture_output=True, text=True, timeout=8)
device_matches = bool(re.search(r'^\s*NPU ID\s*:\s*0\s*$', p.stdout, re.M))
empty = 'No process in device.' in p.stdout
process_fields = len(re.findall(r'Process id\s*:', p.stdout, re.I))
state = 'indeterminate'
if p.returncode == 0 and not p.stderr and device_matches:
    if process_fields and not empty:
        state = 'busy'
    elif empty and not process_fields:
        state = 'idle'
print(json.dumps({'state':state,'query_exit':p.returncode,'query_stderr_bytes':len(p.stderr.encode()),
                  'device_matches':device_matches,'empty_marker':empty,'process_fields':process_fields}))
'''
    deadline = time.monotonic() + 120
    while True:
        readings = []
        for index, client in zip(INDICES, clients):
            row = {"host_index": index, "device": 0, **remote_json(client, probe)}
            evidence.append(row)
            readings.append(row["state"])
        if readings == ["idle", "idle"]:
            return
        if "indeterminate" in readings:
            raise RuntimeError("DEVICE_OCCUPANCY_INDETERMINATE")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError("DEVICE_OCCUPANCY_WAIT_EXPIRED")
        time.sleep(min(5, remaining))


def claim(name, data):
    with (ROOT / name).open("x", encoding="utf-8") as stream:
        json.dump(data, stream)


def main():
    logging.disable(logging.CRITICAL)
    ROOT.mkdir(parents=True, exist_ok=True)
    old = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(old / "urma-bench" / "ssh-deps"))
    clients = []
    occupancy = []
    stage, label = "connect", ""
    try:
        hosts = [credentials()[0][i] for i in INDICES]
        for index in INDICES:
            clients.append(connect(index))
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
        print(json.dumps({"hccl": "USER_CONFIRMED_PRIOR_QUALIFICATION", "rerun": False}))
        stage = "prepare_read_plan"
        name = "read-13-k4-single-5735f1d7.json"
        plan = REMOTE + "/plans/" + name
        script = f'''import hashlib,json,pathlib,subprocess,tempfile
p = pathlib.Path({plan!r})
with tempfile.TemporaryDirectory(dir=p.parent) as directory:
    candidate = pathlib.Path(directory)/p.name
    subprocess.run(['python3', {REMOTE + '/source/tools/urma_coalesce_bench/plan.py'!r},
        '--pair-tokens','13','--k','4','--groups-per-db','1','--aiv','1','--six-port','0',
        '--direction','read','--submit','single','--output',str(candidate)], capture_output=True, timeout=15, check=True)
    data = candidate.read_bytes()
    try:
        with p.open('xb') as stream:
            stream.write(data)
    except FileExistsError:
        assert p.read_bytes() == data
print(json.dumps({{'sha256':hashlib.sha256(data).hexdigest()}}))
'''
        digest = remote_json(clients[0], script)['sha256']
        local = ROOT / name
        with clients[0].open_sftp() as sftp:
            sftp.get_channel().settimeout(30)
            sftp.get(plan, str(local))
        assert hashlib.sha256(local.read_bytes()).hexdigest() == digest
        with clients[1].open_sftp() as sftp:
            sftp.get_channel().settimeout(30)
            try:
                sftp.stat(plan)
            except FileNotFoundError:
                with sftp.open(plan, "wx") as stream:
                    stream.write(local.read_bytes())
        remote_json(clients[1], "import json,pathlib,hashlib; assert hashlib.sha256(pathlib.Path(" + repr(plan) +
                    ").read_bytes()).hexdigest()==" + repr(digest) + "; print(json.dumps({'plan_match':True}))")
        stage = "bootstrap_port"
        remote_json(clients[0], "import json,socket; s=socket.socket(); s.bind((" + repr(hosts[0]) +
                    ",45936)); s.close(); print(json.dumps({'port_available':True}))")
        stage = "wait_for_idle_pair"
        wait_for_idle(clients, occupancy)
        print(json.dumps({"occupancy_before_launch": occupancy[-2:]}))
        claim("pair36-read-attempt.json", {"revision": REVISION, "hosts": INDICES, "devices": [0, 0],
                                          "rows": 13, "k": 4, "submit": "single", "plan_sha256": digest})
        stage, label = "read_execute", "pair36-read-13-k4-single"
        install = REMOTE + "/install-off"
        shell = ("export LD_LIBRARY_PATH=" + shlex.quote(install + "/lib") + ':"${LD_LIBRARY_PATH:-}"; '
                 "export TILEXR_COMM_ID=" + shlex.quote(hosts[0] + ":45936") + "; "
                 "export URMA_BENCH_DEVICE=0 URMA_BENCH_WARMUP=3 URMA_BENCH_REPEAT=5 "
                 "URMA_BENCH_ALIGN_START=0 TILEXR_UDMA_ATTACH_EXISTING_RA=1; exec " +
                 shlex.join([install + "/bin/tilexr_urma_coalesce", plan]))
        mpi_run(clients, hosts, ["bash", "-c", shell], ROOT, label, 180, emit=False)
        stage = "read_validate"
        result = measure_read(ROOT, label, 13, 4, "single", 5)
        result['host_indices'] = INDICES
        (ROOT / "pair36-read-result.json").write_text(json.dumps(result))
        print(json.dumps(result))
        return 0
    except Exception as exc:
        text = saved_output(ROOT, label) if label else ''
        result = {"status": "FAIL", "stage": stage, "error_type": type(exc).__name__, "revision": REVISION,
                  "host_indices": INDICES, "status_codes": re.findall(r'status=(-?\d+)', text)[-12:],
                  "payload_guard_validated": False, "occupancy": occupancy[-6:]}
        (ROOT / "pair36-read-failure.json").write_text(json.dumps(result))
        print(json.dumps(result))
        return 2
    finally:
        for client in clients:
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
