#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""复用单 WQE 探针，在 Pod 4、5、7 上选择两台空闲主机验证 READ/single。"""
from concurrent.futures import ThreadPoolExecutor
import hashlib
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
    5: DEVICE_CANDIDATES,
}
PORT = 45948


def remote_json(client, script, *, cann=True, timeout=25):
    command = (ENV if cann else "") + "exec " + shlex.join(["timeout", "-k", "3", str(timeout), "python3", "-c", script])
    stdin, out, err = client.exec_command("bash -c " + shlex.quote(command), timeout=timeout + 10)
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


def select_devices(clients):
    deadline = time.monotonic() + 120
    with ThreadPoolExecutor(max_workers=len(clients)) as pool:
        while True:
            tasks = {index: pool.submit(probe_host, index, client) for index, client in clients.items()}
            selected = {index: task.result() for index, task in tasks.items()}
            available = {index: device for index, device in selected.items() if device is not None}
            if len(available) >= 2:
                checks = {index: pool.submit(occupancy, clients[index], (device,))
                          for index, device in available.items()}
                reports = [{"host_index": index, **check.result()[0]} for index, check in checks.items()]
                print(json.dumps({"occupancy_before_launch": reports}))
                ready = [(row["host_index"], row["device"]) for row in reports if row["state"] == "idle"]
                if len(ready) >= 2:
                    indices, devices = zip(*ready[:2])
                    return indices, devices
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(5, remaining))
    raise RuntimeError("TWO_IDLE_POD_HOSTS_NOT_FOUND")


def stage_runtime(client, root, remote, revision):
    archive = root / "runtime.tar.gz"
    prepared = json.loads((root / "runtime-prepare.stdout.json").read_text(encoding="utf-8"))
    checksum = prepared["archive_sha256"]
    assert prepared["revision"] == revision and prepared["status"] == "PASS"
    assert hashlib.sha256(archive.read_bytes()).hexdigest() == checksum
    helper = Path(__file__).with_name("remote_stage_read_runtime.py")
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(60)
        try:
            sftp.stat(remote)
        except FileNotFoundError:
            sftp.mkdir(remote, mode=0o700)
        sftp.put(str(archive), remote + "/runtime.tar.gz")
        sftp.put(str(helper), remote + "/remote_stage_read_runtime.py")
    remote_json(client, ("import hashlib,pathlib,subprocess; "
        "r=pathlib.Path(" + repr(remote) + "); "
        "assert hashlib.sha256((r/'runtime.tar.gz').read_bytes()).hexdigest()==" + repr(checksum) + "; "
        "subprocess.run(['python3',str(r/'remote_stage_read_runtime.py'),str(r),'verify'," +
        repr(revision) + "],check=True,timeout=110)"), timeout=120)


def prepare_runtime(client, root, remote, revision, rows, k, submits):
    helper = Path(__file__).with_name("remote_stage_read_runtime.py")
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(60)
        sftp.put(str(helper), remote + "/remote_stage_read_runtime.py")
        script = ("import subprocess; subprocess.run(" +
                  repr(["python3", remote + "/remote_stage_read_runtime.py", remote, "prepare",
                        revision, *[f"{rows}:{k}:{submit}" for submit in submits]]) + ", check=True, timeout=160)")
        report = remote_json(client, script, timeout=175)
        assert report["status"] == "PASS" and report["revision"] == revision
        sftp.get(remote + "/runtime.tar.gz", str(root / "runtime.tar.gz"))
    (root / "runtime-prepare.stdout.json").write_text(json.dumps(report), encoding="utf-8")


def main(*, root=ROOT, remote=REMOTE, revision=REVISION, rows=1, k=1, cqes=1,
         repeats=1, port=PORT, build_host=None, submits=("single",), warmups=0):
    logging.disable(logging.CRITICAL)
    root.mkdir(parents=True, exist_ok=True)
    old = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(old / "urma-bench" / "ssh-deps"))
    clients = {}
    indices = ()
    stage, label = "reuse_verified_deploy", ""
    try:
        assert not (root / "read-attempt.json").exists()
        build = json.loads((root / "host0-build.stdout.json").read_text(encoding="utf-8"))
        assert build["revision"] == revision and build["status"] == "PASS"
        if build_host is not None:
            stage = "prepare_runtime"
            with connect(build_host) as client:
                prepare_runtime(client, root, remote, revision, rows, k, submits)
        else:
            verified = json.loads((root / "runtime-verify.stdout.json").read_text(encoding="utf-8"))
            assert verified["revision"] == revision and verified["status"] == "PASS"
        expected = next(row["artifact_sha256"] for row in build["builds"] if row["profile"] == "OFF")
        inventory = credentials()[0]
        cases = {submit: f"read-{rows}-k{k}-{submit}" for submit in submits}
        plans = {submit: remote + f"/plans/{case}.json" for submit, case in cases.items()}
        identities = []
        for index in HOST_CANDIDATES:
            stage = f"host{index}_prepare"
            script = ("import json,hashlib,pathlib,os; "
                "r=pathlib.Path(" + repr(remote) + "); "
                "s=json.loads((r/'build-summary.json').read_text()); "
                "assert s['revision']==" + repr(revision) + "; "
                "b=next(b for b in s['builds'] if b['profile']=='OFF'); "
                "assert b['artifact_sha256']==" + repr(expected) + "; "
                "assert all(hashlib.sha256((r/'install-off'/p).read_bytes()).hexdigest()==h for p,h in b['artifact_sha256'].items()); "
                "plans=" + repr(plans) + "; "
                "print(json.dumps({'artifacts_match':True,'revision':s['revision'],"
                "'plan_sha256':{k:hashlib.sha256(pathlib.Path(p).read_bytes()).hexdigest() for k,p in plans.items()}}))")
            client = None
            try:
                client = connect(index)
                if (build_host is not None and index != build_host) or (build_host is None and index == 5):
                    stage_runtime(client, root, remote, revision)
                row = remote_json(client, script)
                remote_json(client, "import json,socket; s=socket.socket(); s.bind((" + repr(inventory[index]) +
                            f",{port})); s.close(); print(json.dumps({{'port_available':True}}))")
                identities.append({"host_index": index, **row})
                clients[index] = client
                client = None
            except Exception as exc:
                print(json.dumps({"host_index": index, "stage": stage, "error_type": type(exc).__name__}))
            finally:
                if client is not None:
                    client.close()
        print(json.dumps({"prerequisites": identities}))
        stage = "read_plan_identity"
        assert len(clients) >= 2
        digests = identities[0]["plan_sha256"]
        assert all(row["plan_sha256"] == digests for row in identities)
        stage = "device_occupancy"
        indices, devices = select_devices(clients)
        hosts = [inventory[index] for index in indices]
        print(json.dumps({"selected_host_indices": indices, "devices": devices}))
        with (root / "read-attempt.json").open("x", encoding="utf-8") as stream:
            json.dump({"revision": revision, "hosts": indices, "devices": devices,
                       "rows": rows, "k": k, "submits": submits, "plan_sha256": digests}, stream)
        install = remote + "/install-off"
        pair = [clients[index] for index in indices]
        results = []
        for case_offset, (submit, case) in enumerate(cases.items()):
            stage, label = "read_execute", case
            if case_offset:
                assert all(occupancy(client, (device,))[0]["state"] == "idle"
                           for client, device in zip(pair, devices))
            shell = (("export LD_LIBRARY_PATH=" + shlex.quote(install + "/lib") + ':"${LD_LIBRARY_PATH:-}"; ') +
                     "export TILEXR_COMM_ID=" + shlex.quote(f"{hosts[0]}:{port + case_offset}") + "; " +
                     f"export URMA_BENCH_WARMUP={warmups} URMA_BENCH_REPEAT={repeats} " +
                     "URMA_BENCH_ALIGN_START=0 TILEXR_UDMA_ATTACH_EXISTING_RA=1; " +
                     f'case "$PMI_RANK" in 0) export URMA_BENCH_DEVICE={devices[0]};; ' +
                     f'1) export URMA_BENCH_DEVICE={devices[1]};; *) exit 3;; esac; exec ' +
                     shlex.join([install + "/bin/tilexr_urma_coalesce", plans[submit]]))
            mpi_run(pair, hosts, ["bash", "-c", shell], root, label, 180, emit=False)
            stage = "read_validate"
            result = measure_read(root, label, rows, k, submit, repeats, cqes=cqes, revision=revision)
            result.update(host_indices=indices, devices=devices)
            results.append(result)
            (root / f"{case}-result.json").write_text(json.dumps(result), encoding="utf-8")
            print(json.dumps(result))
        if submits == ("batch", "coalesce"):
            batch, merged = results
            assert batch["doorbells"] == merged["doorbells"] and batch["cqes"] == merged["cqes"]
            bw_ratio = merged["cross_node_GBps_p50_unaligned"] / batch["cross_node_GBps_p50_unaligned"]
            latency_ratio = merged["elapsed_ns_p50_unaligned"] / batch["elapsed_ns_p50_unaligned"]
            comparison = {"rows": rows, "k": k, "revision": revision, "hosts": indices, "devices": devices,
                          "bytes": rows * 5280, "bandwidth_gain_pct": (bw_ratio - 1) * 100,
                          "elapsed_reduction_pct": (1 - latency_ratio) * 100,
                          "wqes_reduced_pct": (1 - merged["wqes"] / batch["wqes"]) * 100}
            (root / "read-comparison.json").write_text(json.dumps(comparison), encoding="utf-8")
            print(json.dumps({"comparison": comparison}))
        else:
            (root / "read-result.json").write_text(json.dumps(results[-1]), encoding="utf-8")
        return 0
    except Exception as exc:
        text = saved_output(root, label) if label else ''
        result = {"status": "FAIL", "stage": stage, "error_type": type(exc).__name__, "revision": revision,
                  "host_indices": indices, "status_codes": re.findall(r'status=(-?\d+)', text)[-12:],
                  "payload_guard_validated": False}
        (root / "read-failure.json").write_text(json.dumps(result))
        print(json.dumps(result))
        return 2
    finally:
        for client in clients.values():
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
