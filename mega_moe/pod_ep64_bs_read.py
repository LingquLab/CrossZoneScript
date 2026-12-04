#!/usr/bin/env python3
"""等待 64 张卡空闲，跑完指定 BS 的两种直传 READ 分桶。"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import gzip
from hashlib import sha256
import json
import logging
from pathlib import Path
import re
import sys
import time

from pod_common import credentials
from pod_ep64_mte_read import ROOT as EXPERT_256, check_files, connect_hosts, read_json, upload_plans
from pod_ep64_read import CASES, FIXTURE, PRIOR, REVISION, ROOT as RDMA_ROOT, check_idle, measure, prepare_plans, run_case

BS_OPTIONS = (32, 64, 128, 512, 1024)
SCOPES = ("expert_peer", "peer")
WAIT_SECONDS = 120
SOURCE_FIXTURE = FIXTURE.with_name("ep64-t1024-e384-top6-uniform.json.gz")


def prepare_fixture(root, bs):
    data = json.loads(gzip.decompress(SOURCE_FIXTURE.read_bytes()))
    previous = read_json(FIXTURE)
    assert len(data["topk_idx"]) == 64 and data["tokens_per_rank"] == 1024
    assert [rank[:256] for rank in data["topk_idx"]] == previous["topk_idx"]
    assert all(len(rank) == 1024 for rank in data["topk_idx"])
    data["tokens_per_rank"] = bs
    data["topk_idx"] = [rank[:bs] for rank in data["topk_idx"]]
    fixture = root / "route.json"
    fixture.write_text(json.dumps(data, separators=(",", ":")), encoding="utf-8")
    return fixture


def wait_for_bs512(iteration, sweep_root):
    receipt = Path("runs") / "pod-ep64-bs512-read" / str(iteration) / "execution" / "execution.json"
    deadline = time.monotonic() + 900
    while time.monotonic() < deadline:
        try:
            record = read_json(receipt)
        except (FileNotFoundError, json.JSONDecodeError):
            record = {}
        if record.get("finished") is not None:
            status, exit_code = record["status"], record["exit_code"]
            print(json.dumps({"bs512_status": status, "bs512_exit_code": exit_code}), flush=True)
            if status != "EXITED" or exit_code != 0:
                raise RuntimeError("BS512_DID_NOT_COMPLETE")
            for scope in SCOPES:
                results = read_json(sweep_root / "512" / scope / "ep64-results.json")
                assert [(row["k"], row["submit"]) for row in results] == CASES
                assert all(row["bs"] == 512 and row["scope"] == scope for row in results)
            return
        time.sleep(5)
    raise TimeoutError("BS512_RECEIPT_NOT_READY")


def case_logs(root, label):
    return "\n".join(path.read_text(encoding="utf-8", errors="replace")
                     for path in root.glob(f"{label}-*.log"))


def run_scope(root, fixture, bs, scope, clients, hosts, expected, *, retry_shared_qp_init, wait_seconds):
    root.mkdir(parents=True, exist_ok=True)
    plans = prepare_plans(root, scope, fixture)
    names = {name: f"bs{bs}-{scope}-{name}" for name in plans}
    digests = {remote: sha256((root / name).read_bytes()).hexdigest() for name, remote in names.items()}
    stage, label = "deploy_plans", ""
    case_root = root
    results = []
    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(partial(upload_plans, root=root, names=names), clients))
            list(pool.map(partial(check_files, expected=expected, plans=digests), clients))
        for index, (k, submit) in enumerate(CASES):
            label = f"k{k}-{submit}"
            filename = label + ".json"
            attempt = root / f"{label}-attempt.json"
            result = root / f"{label}-result.json"
            identity = {"revision": REVISION, "bs": bs, "scope": scope, "clock_transport": "mte",
                        "plan_sha256": digests[names[filename]]}
            stage = "resume"
            case_root = root
            port_offset = 0
            if attempt.exists():
                assert read_json(attempt) == identity
                previous = read_json(root / f"{label}-summary.json")
                assert previous["terminated"] and previous["launch_complete"]
                assert previous["errors"] is None and len(previous["exit_codes"]) == 9
                if any(code != 0 for code in previous["exit_codes"].values()):
                    assert retry_shared_qp_init and (bs, scope, label) == (512, "expert_peer", "k3-coalesce")
                    logs = case_logs(root, label)
                    assert re.search(r"init Shared QP communication[^\n]*status=-4\b", logs)
                    assert "URMA_BENCH_CONFIG " not in logs and "URMA_BENCH_SAMPLE " not in logs
                    case_root = root / (label + "-init-retry")
                    case_root.mkdir(exist_ok=True)
                    attempt = case_root / f"{label}-attempt.json"
                    port_offset = 2
                    if attempt.exists():
                        assert read_json(attempt) == identity
                        previous = read_json(case_root / f"{label}-summary.json")
                        assert previous["terminated"] and previous["launch_complete"]
                        assert previous["errors"] is None and len(previous["exit_codes"]) == 9
                        assert all(code == 0 for code in previous["exit_codes"].values())
            if not attempt.exists():
                assert not result.exists()
                stage = "occupancy_before_case"
                check_idle(clients, wait_seconds=wait_seconds)
                with attempt.open("x", encoding="utf-8") as marker:
                    json.dump(identity, marker)
                stage = "benchmark"
                offset = (BS_OPTIONS.index(bs) * len(SCOPES) + SCOPES.index(scope)) * len(CASES) + index
                run_case(clients, hosts, label, case_root, clock_transport="mte", port=46300 + offset * 4 + port_offset,
                         plan_name=names[filename])
            stage = "validate"
            row = {"bs": bs, "scope": scope, **measure(label, plans[filename], case_root)}
            if result.exists():
                assert read_json(result) == row
            else:
                result.write_text(json.dumps(row), encoding="utf-8")
            results.append(row)
            print(json.dumps({"case": row}), flush=True)
        (root / "ep64-results.json").write_text(json.dumps(results), encoding="utf-8")
        return True
    except Exception as exc:
        logs = case_logs(case_root, label) if label else ""
        report = {"bs": bs, "scope": scope, "stage": stage, "case": label, "error": type(exc).__name__,
                  "idle_wait_exhausted": str(exc) == "NOT_ALL_64_CARDS_IDLE", "case_dir": case_root.name,
                  "device_status_codes": sorted(set(re.findall(r"status=(-?\d+)", logs)))[:20]}
        (root / "ep64-failure.json").write_text(json.dumps(report), encoding="utf-8")
        print(json.dumps(report), flush=True)
        return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = parser.parse_args()
    options = read_json(args.args_file)
    bs = options["bs"]
    assert bs in BS_OPTIONS
    scope = options.get("scope")
    assert scope is None or scope in SCOPES
    scopes = (scope,) if scope is not None else SCOPES
    wait_seconds = options.get("idle_wait_seconds", WAIT_SECONDS)
    assert type(wait_seconds) is int and 0 <= wait_seconds <= 900
    sweep_root = RDMA_ROOT.parent / "ep64-direct-bs-sweep"
    root = sweep_root / str(bs)
    root.mkdir(parents=True, exist_ok=True)
    logging.disable(logging.CRITICAL)
    old = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(old / "urma-bench" / "ssh-deps"))
    connected = {}
    stage = "prior_result"
    try:
        for previous in (EXPERT_256, RDMA_ROOT / "mte-peer"):
            assert [(row["k"], row["submit"]) for row in read_json(previous / "ep64-results.json")] == CASES
        build = read_json(PRIOR / "host0-build.stdout.json")
        assert build["status"] == "PASS" and build["revision"] == REVISION
        expected = next(row["artifact_sha256"] for row in build["builds"] if row["profile"] == "OFF")
        predecessor = options.get("after_bs512_iteration")
        if predecessor is not None:
            stage = "wait_for_bs512"
            assert bs == 1024 and type(predecessor) is int and predecessor > 0
            wait_for_bs512(predecessor, sweep_root)
        stage = "prepare_fixture"
        fixture = prepare_fixture(root, bs)
        stage = "connect"
        hosts = credentials()[0]
        clients = connect_hosts(connected)
        stage = "test_scopes"
        for scope in scopes:
            if not run_scope(root / scope, fixture, bs, scope, clients, hosts, expected,
                             retry_shared_qp_init=options.get("retry_shared_qp_init") is True,
                             wait_seconds=wait_seconds):
                return 2
        print(json.dumps({"bs": bs, "scopes": list(scopes), "completed_cases": len(CASES) * len(scopes)}))
        return 0
    except Exception as exc:
        report = {"bs": bs, "stage": stage, "error": type(exc).__name__}
        (root / "ep64-failure.json").write_text(json.dumps(report), encoding="utf-8")
        print(json.dumps(report))
        return 2
    finally:
        for client in connected.values():
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
