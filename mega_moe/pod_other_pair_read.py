#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""从其他 Pod 中选两台有空闲设备的主机，复用固定产物运行 Dispatch READ。"""
import hashlib
import json
import logging
from pathlib import Path
import re
import shlex
import sys
import tarfile
import time

from pod_common import connect, credentials
from pod_deploy_build import REVISION, TREE
from pod_hccl_qualify import mpi_run
from pod_pair13 import measure_read, saved_output
from pod_pair36_read import ROOT, claim, remote_json, scan_devices

OLD = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8" / "urma-bench"
PLAN = "read-13-k4-single-5735f1d7.json"
ARTIFACTS = (
    "bin/tilexr_urma_coalesce", "lib/libtile-comm.so", "lib/libtilexr-diagnostics.so",
    "lib/tilexr/kernels/tilexr_urma_coalesce.o", "lib/tilexr/kernels/tilexr_diagnostics_op.o",
)
LABEL = "pod03-wait-read-13-k4-single"
PREVIOUS = "other-pair-read-13-k4-single"
POD_CANDIDATES = (2, 3, 0, 1)


def load_runtime():
    plan = (ROOT / PLAN).read_bytes()
    parsed = json.loads(plan)
    expected = {"world_size": 2, "ranks_per_node": 1, "direction": "read", "submit": "single", "k": 4,
                "aiv": 1, "network_aiv": 1, "six_port": 0, "bucket_histogram": {"13": 1}}
    assert all(parsed[key] == value for key, value in expected.items())
    archive = OLD / REVISION / "write-runtime.tar.gz"
    assert archive.stat().st_size < 64 * 1024 * 1024
    with tarfile.open(archive, "r:gz") as package:
        summary = json.load(package.extractfile("build-summary.json"))
        assert summary["revision"] == REVISION and summary["tree"] == TREE and summary["status"] == "PASS"
        build, = (b for b in summary["builds"] if b["profile"] == "OFF")
        assert build["revision"] == REVISION and build["runtime_link_check"] is True
        hashes = build["artifact_sha256"]
        assert set(hashes) == set(ARTIFACTS)
        files = {}
        for name in ARTIFACTS:
            member = package.getmember("install-off/" + name)
            assert member.isfile() and member.size < 64 * 1024 * 1024
            data = package.extractfile(member).read()
            assert hashlib.sha256(data).hexdigest() == hashes[name]
            files[name] = data
    files[PLAN] = plan
    return files


def stage_runtime(client, files, directory):
    remote_json(client, f'''import json,pathlib
root = pathlib.Path({directory!r})
assert pathlib.Path('/usr/local/Ascend/cann-9.2.0').is_dir()
assert pathlib.Path('/home/anaconda3/bin/mpiexec').is_file()
root.mkdir(mode=0o700)
for name in ('bin','lib/tilexr/kernels'):
    (root/name).mkdir(parents=True)
print(json.dumps({{'prepared':True}}))
''')
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(30)
        for name, data in files.items():
            with sftp.open(directory + "/" + name, "wx") as stream:
                stream.write(data)
    hashes = {name: hashlib.sha256(data).hexdigest() for name, data in files.items()}
    remote_json(client, f'''import hashlib,json,os,pathlib,subprocess
root = pathlib.Path({directory!r})
for name,digest in {hashes!r}.items():
    assert hashlib.sha256((root/name).read_bytes()).hexdigest()==digest
env = dict(os.environ, LD_LIBRARY_PATH=str(root/'lib')+':'+os.environ.get('LD_LIBRARY_PATH',''))
for binary in (root/'bin').iterdir():
    binary.chmod(0o700)
    result = subprocess.run(['ldd',str(binary)], env=env, capture_output=True,text=True,timeout=8)
    assert result.returncode==0 and 'not found' not in result.stdout and '/devlib/' not in result.stdout
    assert '/driver/lib64/driver/libascend_hal.so' in result.stdout
print(json.dumps({{'artifacts_match':True,'runtime_link_check':'PASS'}}))
''')


def main():
    logging.disable(logging.CRITICAL)
    sys.path.insert(0, str(OLD / "ssh-deps"))
    ROOT.mkdir(parents=True, exist_ok=True)
    stage = "existing_launch_records"
    connected, reports = [], []
    try:
        prior_failure = ROOT / (PREVIOUS + "-failure.json")
        if prior_failure.is_file():
            prior = json.loads(prior_failure.read_text(encoding="utf-8"))
            print(json.dumps({"previous_stage": prior.get("stage"), "previous_error_type": prior.get("error_type"),
                              "previous_status_codes": prior.get("status_codes", [])}))
        assert not any((ROOT / name).exists() for name in (
            "pair36-read-attempt.json", "pair36-read-selected-attempt.json",
            PREVIOUS + "-attempt.json", "pod03-read-13-k4-single-attempt.json", LABEL + "-attempt.json"))
        stage = "reuse_verified_artifacts"
        files = load_runtime()
        stage = "connect_pod03"
        directory = "/tmp/mega-moe-dispatch-5735f1d7-pod03-wait-" + REVISION[:8]
        pod_hosts, _, _ = credentials()
        for index in POD_CANDIDATES:
            try:
                connected.append((index, connect(index)))
            except Exception as exc:
                reports.append({"host_index": index, "stage": stage, "error_type": type(exc).__name__})
        if len(connected) < 2:
            raise RuntimeError("FEWER_THAN_TWO_REACHABLE_PODS")
        stage = "wait_for_idle_pods"
        deadline = time.monotonic() + 120
        connection_errors = reports.copy()
        while True:
            selected = []
            reports = connection_errors.copy()
            for index, client in connected:
                if time.monotonic() >= deadline:
                    break
                try:
                    observations = scan_devices(client, range(4))
                    reports.append({"host_index": index, "stage": stage, "occupancy": observations})
                    if observations[-1]["state"] == "idle":
                        selected.append((index, client))
                        if len(selected) == 2:
                            break
                except Exception as exc:
                    reports.append({"host_index": index, "stage": stage, "error_type": type(exc).__name__})
            if len(selected) == 2:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError("IDLE_POD_PAIR_WAIT_EXPIRED")
            time.sleep(min(10, remaining))
        for index, client in selected:
            stage = f"deploy_runtime_pod{index}"
            stage_runtime(client, files, directory)
        clients = [client for _, client in selected]
        indices = [index for index, _ in selected]
        hosts = [pod_hosts[index] for index in indices]
        stage = "bootstrap_port"
        port = 45941
        remote_json(clients[0], f"import json,socket; s=socket.socket(); s.bind(({hosts[0]!r},{port})); "
                    "s.close(); print(json.dumps({'port_available':True}))")
        stage = "confirm_idle_pair"
        devices = []
        for index, client in selected:
            observations = scan_devices(client, range(4))
            reports.append({"host_index": index, "stage": stage, "occupancy": observations})
            assert observations[-1]["state"] == "idle"
            devices.append(observations[-1]["device"])
        placement = {"host_indices": indices, "devices": devices, "revision": REVISION,
                     "plan_sha256": hashlib.sha256(files[PLAN]).hexdigest()}
        print(json.dumps(placement))
        claim(LABEL + "-attempt.json", placement)
        stage = "read_execute"
        shell = ("export LD_LIBRARY_PATH=" + shlex.quote(directory + "/lib") + ':"${LD_LIBRARY_PATH:-}"; '
                 "export TILEXR_COMM_ID=" + shlex.quote(hosts[0] + ":" + str(port)) + "; "
                 "export URMA_BENCH_WARMUP=3 URMA_BENCH_REPEAT=5 "
                 "URMA_BENCH_ALIGN_START=0 TILEXR_UDMA_ATTACH_EXISTING_RA=1; "
                 f'case "$PMI_RANK" in 0) export URMA_BENCH_DEVICE={devices[0]};; '
                 f'1) export URMA_BENCH_DEVICE={devices[1]};; *) exit 3;; esac; exec ' +
                 shlex.join([directory + "/bin/tilexr_urma_coalesce", directory + "/" + PLAN]))
        mpi_run(clients, hosts, ["bash", "-c", shell], ROOT, LABEL, 180, emit=False)
        stage = "read_validate"
        result = {**measure_read(ROOT, LABEL, 13, 4, "single", 5), **placement}
        (ROOT / (LABEL + "-result.json")).write_text(json.dumps(result))
        print(json.dumps(result))
        return 0
    except Exception as exc:
        log = saved_output(ROOT, LABEL) if stage in ("read_execute", "read_validate") else ''
        result = {"status": "FAIL", "stage": stage, "error_type": type(exc).__name__, "pod_checks": reports,
                  "revision": REVISION, "status_codes": re.findall(r'status=(-?\d+)', log)[-12:]}
        (ROOT / (LABEL + "-failure.json")).write_text(json.dumps(result))
        print(json.dumps(result))
        return 2
    finally:
        for _, client in connected:
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
