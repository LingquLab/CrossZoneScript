#!/usr/bin/env python3
"""复用已部署的 EP64 READ 产物，改用 MTE 同步时钟。"""
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from hashlib import sha256
import json
import logging
from pathlib import Path
import re
import sys
import time

from pod_common import connect, credentials
from pod_ep64_read import (
    CASES, PRIOR, REMOTE, REVISION, ROOT as RDMA_ROOT,
    check_idle, measure, prepare_plans, run_case,
)
from pod_read_one_wqe import remote_json

ROOT = RDMA_ROOT / "mte-sequential"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def check_files(client, expected, plans):
    check = f"""import hashlib, json
from pathlib import Path
root = Path({REMOTE!r})
for name, digest in {expected!r}.items():
    assert hashlib.sha256((root / 'install-off' / name).read_bytes()).hexdigest() == digest
for name, digest in {plans!r}.items():
    assert hashlib.sha256((root / name).read_bytes()).hexdigest() == digest
print(json.dumps({{'identity': 'PASS'}}))
"""
    assert remote_json(client, check, cann=False) == {"identity": "PASS"}


def upload_plans(client, root, names):
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(45)
        for name, remote_name in names.items():
            sftp.put(str(root / name), f"{REMOTE}/{remote_name}")


def main(*, scope="expert_peer"):
    assert scope in {"expert_peer", "peer"}
    root = ROOT if scope == "expert_peer" else RDMA_ROOT / "mte-peer"
    logging.disable(logging.CRITICAL)
    root.mkdir(parents=True, exist_ok=True)
    old = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(old / "urma-bench" / "ssh-deps"))
    connected = {}
    stage, label = "prior_result", ""
    try:
        assert not (root / "run-attempt.json").exists()
        assert not (RDMA_ROOT / "mte" / "run-attempt.json").exists()
        attempt = read_json(RDMA_ROOT / "run-attempt.json")
        previous = read_json(RDMA_ROOT / "k1-batch-summary.json")
        failure = read_json(RDMA_ROOT / "ep64-failure.json")
        assert attempt["revision"] == REVISION and attempt["ranks"] == 64
        assert previous["terminated"] and previous["launch_complete"]
        assert failure["stage"] == "benchmark" and failure["case"] == "k1-batch"
        assert not (RDMA_ROOT / "ep64-results.json").exists()
        plan_hashes = attempt["plans"]
        plans = {}
        for k, submit in CASES:
            name = f"k{k}-{submit}.json"
            path = RDMA_ROOT / name
            assert sha256(path.read_bytes()).hexdigest() == plan_hashes[name]
            plans[name] = read_json(path)
        if scope == "peer":
            stage = "prepare_peer_plans"
            expert = read_json(ROOT / "ep64-results.json")
            assert [(row["k"], row["submit"]) for row in expert] == CASES
            assert all(read_json(ROOT / f"k{k}-{submit}-summary.json")["terminated"] for k, submit in CASES)
            peer_plans = prepare_plans(root, scope)
            for name, plan in peer_plans.items():
                assert plan["input_id"] == plans[name]["input_id"]
                assert plan["scope"] == scope
            plans = peer_plans
        build = read_json(PRIOR / "host0-build.stdout.json")
        assert build["status"] == "PASS" and build["revision"] == REVISION
        expected = next(row["artifact_sha256"] for row in build["builds"] if row["profile"] == "OFF")
        stage = "connect"
        hosts = credentials()[0]
        failed = {}
        for index in range(8):
            if index:
                time.sleep(1)
            try:
                connected[index] = connect(index)
            except Exception as exc:
                failed[index] = type(exc).__name__
        retry = [index for index, error in failed.items() if error == "AuthenticationException"]
        if retry:
            print(json.dumps({"ssh_retry_pods": retry}), flush=True)
            time.sleep(8)
        for index in retry:
            try:
                connected[index] = connect(index)
            except Exception as exc:
                failed[index] = type(exc).__name__
            else:
                del failed[index]
            time.sleep(1)
        if failed:
            print(json.dumps({"connect_failures": [{"host_index": index, "error_type": error}
                                                   for index, error in failed.items()]}), flush=True)
            raise RuntimeError("EP64_REQUIRES_ALL_EIGHT_PODS")
        clients = [connected[index] for index in range(8)]
        with ThreadPoolExecutor(max_workers=8) as pool:
            stage = "deployed_identity"
            list(pool.map(partial(check_files, expected=expected, plans=plan_hashes), clients))
            names = {name: name if scope == "expert_peer" else "peer-" + name for name in plans}
            if scope == "peer":
                stage = "deploy_peer_plans"
                digests = {remote: sha256((root / name).read_bytes()).hexdigest() for name, remote in names.items()}
                list(pool.map(partial(upload_plans, root=root, names=names), clients))
                list(pool.map(partial(check_files, expected=expected, plans=digests), clients))
                plan_hashes = digests
        print(json.dumps({"pod_count": 8, "artifact_match": True, "clock_transport": "mte", "scope": scope}), flush=True)
        results = []
        for index, (k, submit) in enumerate(CASES):
            label = f"k{k}-{submit}"
            stage = "occupancy_before_case"
            check_idle(clients)
            if index == 0:
                with (root / "run-attempt.json").open("x", encoding="utf-8") as marker:
                    json.dump({"revision": REVISION, "plans": plan_hashes, "clock_transport": "mte", "scope": scope}, marker)
            stage = "benchmark"
            port = (46150 if scope == "expert_peer" else 46200) + index * 4
            run_case(clients, hosts, label, root, clock_transport="mte", port=port, plan_name=names[label + ".json"])
            stage = "validate"
            row = measure(label, plans[label + ".json"], root)
            results.append(row)
            (root / "ep64-results.json").write_text(json.dumps(results), encoding="utf-8")
            print(json.dumps({"case": row}), flush=True)
        return 0
    except Exception as exc:
        logs = "\n".join(path.read_text(encoding="utf-8", errors="replace")
                         for path in root.glob(f"{label}-*.log")) if label else ""
        report = {"stage": stage, "case": label, "error": type(exc).__name__,
                  "device_status_codes": sorted(set(re.findall(r"status=(-?\d+)", logs)))[:20],
                  "clock_calibration_error": "failed: calibrate clock" in logs.lower()}
        (root / "ep64-failure.json").write_text(json.dumps(report), encoding="utf-8")
        print(json.dumps(report))
        return 2
    finally:
        for client in connected.values():
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
