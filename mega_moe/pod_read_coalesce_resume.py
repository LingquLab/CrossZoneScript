#!/usr/bin/env python3
"""复用 batch 的产物和设备，补测同一任务表的 coalesce 并计算收益。"""
from concurrent.futures import ThreadPoolExecutor
import json
import logging
from pathlib import Path
import re
import shlex
import sys
import time

from pod_common import connect, credentials
from pod_hccl_qualify import mpi_run
from pod_pair13 import measure_read, saved_output
from pod_read_one_wqe import occupancy, remote_json
from pod_simt_ub_read_run import REMOTE, REVISION, ROOT

LABEL = "read-256-k4-coalesce"
RUN_ROOT = ROOT / "coalesce-resume"
PORT = 45952


def wait_idle(clients, devices):
    deadline = time.monotonic() + 120
    with ThreadPoolExecutor(max_workers=2) as pool:
        while True:
            tasks = [pool.submit(occupancy, client, (device,)) for client, device in zip(clients, devices)]
            states = [task.result()[0]["state"] for task in tasks]
            print(json.dumps({"device_states": states}))
            if states == ["idle", "idle"]:
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RuntimeError("BATCH_DEVICES_NOT_IDLE")
            time.sleep(min(5, remaining))


def main():
    logging.disable(logging.CRITICAL)
    RUN_ROOT.mkdir(parents=True, exist_ok=True)
    previous = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(previous / "urma-bench" / "ssh-deps"))
    clients = []
    stage = "prior_run"
    try:
        assert not (ROOT / (LABEL + "-summary.json")).exists()
        assert not (RUN_ROOT / "read-attempt.json").exists()
        attempt = json.loads((ROOT / "read-attempt.json").read_text(encoding="utf-8"))
        batch = json.loads((ROOT / "read-256-k4-batch-result.json").read_text(encoding="utf-8"))
        build = json.loads((ROOT / "host0-build.stdout.json").read_text(encoding="utf-8"))
        assert batch["revision"] == attempt["revision"] == build["revision"] == REVISION
        assert batch["status"] == build["status"] == "PASS" and batch["data_and_guard"] == "PASS"
        assert (batch["rows"], batch["k"], batch["wqes"], batch["doorbells"], batch["cqes"]) == (256, 4, 256, 64, 1)
        indices, devices = attempt["hosts"], attempt["devices"]
        assert indices == batch["host_indices"] == [4, 7] and devices == batch["devices"] == [0, 1]
        expected = next(row["artifact_sha256"] for row in build["builds"] if row["profile"] == "OFF")
        plan_digest = attempt["plan_sha256"]["coalesce"]
        inventory = credentials()[0]
        hosts = [inventory[index] for index in indices]
        plan = f"{REMOTE}/plans/{LABEL}.json"
        check = f"""import hashlib, json
from pathlib import Path
root = Path({REMOTE!r})
for name, digest in {expected!r}.items():
    assert hashlib.sha256((root / 'install-off' / name).read_bytes()).hexdigest() == digest
assert hashlib.sha256(Path({plan!r}).read_bytes()).hexdigest() == {plan_digest!r}
print(json.dumps({{'identity': 'PASS'}}))
"""
        for index in indices:
            stage = f"host{index}_identity"
            clients.append(connect(index))
            assert remote_json(clients[-1], check) == {"identity": "PASS"}
        stage = "bootstrap_port"
        remote_json(clients[0], f"import json,socket; s=socket.socket(); s.bind(({hosts[0]!r},{PORT})); "
                    "s.close(); print(json.dumps({'port_available':True}))")
        stage = "device_occupancy"
        wait_idle(clients, devices)
        with (RUN_ROOT / "read-attempt.json").open("x", encoding="utf-8") as stream:
            json.dump({"revision": REVISION, "hosts": indices, "devices": devices, "plan_sha256": plan_digest}, stream)

        stage = "read_execute"
        install = REMOTE + "/install-off"
        shell = (("export LD_LIBRARY_PATH=" + shlex.quote(install + "/lib") + ':"${LD_LIBRARY_PATH:-}"; ') +
                 "export TILEXR_COMM_ID=" + shlex.quote(f"{hosts[0]}:{PORT}") + "; " +
                 "export URMA_BENCH_WARMUP=5 URMA_BENCH_REPEAT=20 URMA_BENCH_ALIGN_START=0 "
                 "TILEXR_UDMA_ATTACH_EXISTING_RA=1; "
                 'case "$PMI_RANK" in 0) export URMA_BENCH_DEVICE=0;; 1) export URMA_BENCH_DEVICE=1;; '
                 '*) exit 3;; esac; exec ' + shlex.join([install + "/bin/tilexr_urma_coalesce", plan]))
        mpi_run(clients, hosts, ["bash", "-c", shell], RUN_ROOT, LABEL, 180, emit=False)
        stage = "read_validate"
        merged = measure_read(RUN_ROOT, LABEL, 256, 4, "coalesce", 20, cqes=1, revision=REVISION)
        assert (merged["wqes"], merged["doorbells"], merged["cqes"]) == (64, 64, 1)
        merged.update(host_indices=indices, devices=devices)
        latency = "elapsed_ns_p50_unaligned"
        bandwidth = "cross_node_GBps_p50_unaligned"
        assert batch[latency] > 0 and batch[bandwidth] > 0
        report = {"batch": batch, "coalesce": merged,
                  "bandwidth_gain_pct": 100 * (merged[bandwidth] / batch[bandwidth] - 1),
                  "elapsed_reduction_pct": 100 * (1 - merged[latency] / batch[latency]),
                  "wqes_reduced_pct": 100 * (1 - merged["wqes"] / batch["wqes"])}
        (RUN_ROOT / "read-comparison.json").write_text(json.dumps(report), encoding="utf-8")
        print(json.dumps(report))
        return 0
    except Exception as exc:
        output = saved_output(RUN_ROOT, LABEL) if stage.startswith("read_") else ""
        report = {"status": "FAIL", "stage": stage, "error_type": type(exc).__name__,
                  "status_codes": re.findall(r"status=(-?\d+)", output)[-12:]}
        (RUN_ROOT / "read-failure.json").write_text(json.dumps(report), encoding="utf-8")
        print(json.dumps(report))
        return 2
    finally:
        for client in clients:
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
