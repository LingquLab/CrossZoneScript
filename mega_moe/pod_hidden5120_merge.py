#!/usr/bin/env python3
"""固定运行 EP64、16 AIV、48:16 CLOS QP 的 160 个 hidden 对照用例。"""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from itertools import product
import argparse
import json
import logging
from pathlib import Path
import re
import shlex
import sys

from pod_common import credentials
from pod_deploy_build import main as build
from pod_ep64_mte_read import connect_hosts, read_json
from pod_ep64_read import check_idle
from pod_hccl_qualify import ENV

REVISION = "237742891671867a948c6652963b14052f8454c7"
TREE = "ddc637c6bafa40d69f1e0c56d5c05cfe03e4b034"
BRANCH = "codex/urma-hidden5120-scale160-followup"
BASELINE_SOURCE = (Path.cwd() / "urma-bench" / "6e11dd554e18b42da60a7a94c57da415d38a03e1"
                   / "pod-hidden5120-merge" / "source-git")
HOST_INDICES = tuple(range(8))
QP_SPLIT = (48, 16)
BATCH_SIZES = (64, 128, 32, 256, 512)
HIDDEN_SIZES = (2048, 2560, 3584, 4096, 5120, 7168, 8192, 10240)
MATRIX = ["--scenarios", "clos_fullmesh", "--qps", "48:16", "--batches", "16",
          "--bs", *(str(bs) for bs in BATCH_SIZES), "--directions", "read", "write",
          "--builders", "single", "--packs", "1",
          "--hidden", *(str(hidden) for hidden in HIDDEN_SIZES), "--rank-sync", "none", "drain"]
CASES = [
    f"clos_fullmesh-bs{bs}-{direction}-single-k1-db16-qp48_16-expert_peer-direct-sq0"
    + ("-rank-sync-drain" if sync == "drain" else "")
    + (f"-h{hidden}" if hidden != 5120 else "")
    for bs, direction, hidden, sync in product(BATCH_SIZES, ("read", "write"), HIDDEN_SIZES, ("none", "drain"))
]
CASE_TIMEOUT = 300
RUN_TIMEOUT = len(CASES) * (CASE_TIMEOUT + 5) + 30
PORT = 49300


def configure_rank_groups(revision, tree):
    global REVISION, TREE, ROOT, REMOTE
    assert re.fullmatch(r"[0-9a-f]{40}", revision) and re.fullmatch(r"[0-9a-f]{40}", tree)
    REVISION, TREE = revision, tree
    ROOT = Path.cwd() / "urma-bench" / REVISION / "pod-ep64-hidden-jetty64"
    REMOTE = "/tmp/mega-moe-ceab9981-hidden-jetty64-" + REVISION[:8]


configure_rank_groups(REVISION, TREE)


def emit(data):
    print(json.dumps(data, allow_nan=False), flush=True)


def deploy(client, archive, digest):
    root = shlex.quote(REMOTE)
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(45)
        try:
            sftp.mkdir(REMOTE, mode=0o700)
        except OSError:
            sftp.stat(REMOTE)
        sftp.put(str(archive), f"{REMOTE}/{archive.name}")
    path = shlex.quote(f"{REMOTE}/{archive.name}")
    command = f"printf '%s\\n' {shlex.quote(digest + '  ' + REMOTE + '/' + archive.name)} | sha256sum -c - && tar -xzf {path} -C {root}"
    stdin, out, err = client.exec_command("timeout 90 bash -c " + shlex.quote(command), timeout=100)
    stdin.close()
    out.read()
    err.read()
    if out.channel.recv_exit_status():
        raise RuntimeError("RUNTIME_DEPLOY_FAILED")


def run_node(node, client, bootstrap, results_dir="results"):
    args = ["timeout", "-k", "10", str(RUN_TIMEOUT), "python3",
            f"{REMOTE}/source/tools/urma_coalesce_bench/run.py",
            "--build", f"{REMOTE}/sgl-build", "--output", f"{REMOTE}/{results_dir}",
            "--nodes", str(len(HOST_INDICES)), "--node-index", str(node), "--comm-ip", bootstrap,
            "--port", str(PORT), "--timeout", str(CASE_TIMEOUT), *MATRIX]
    env = (
        f'export LD_LIBRARY_PATH="{REMOTE}/install-off/lib:${{LD_LIBRARY_PATH:-}}"; '
        "export TILEXR_UDMA_ATTACH_EXISTING_RA=1 TILEXR_CLOCK_TRANSPORT=mte; "
    )
    log = shlex.quote(f"{REMOTE}/node{node}-{results_dir}-stderr.log")
    command = "bash -c " + shlex.quote(ENV + env + "exec " + shlex.join(args) + f" 2>{log}")
    stdin, out, err = client.exec_command(command, timeout=RUN_TIMEOUT + 25)
    stdin.close()
    summaries = {}
    with (ROOT / f"node{node}-stdout.jsonl").open("wb") as saved:
        for line in out:
            saved.write(line.encode("utf-8"))
            saved.flush()
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and row.get("node") == node and row.get("name") in CASES:
                summaries[row["name"]] = row
    err.read()
    return out.channel.recv_exit_status(), summaries


def collect(client, nodes, results_dir="results", recover=False):
    verified = []
    per_case = ROOT / "results"
    per_case.mkdir(exist_ok=True)
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(45)
        for index, name in enumerate(CASES, 1):
            passed = sum(summaries.get(name, {}).get("passed") is True for _, summaries in nodes)
            if passed != len(HOST_INDICES):
                emit({"index": index, "case": name, "passed_nodes": passed})
                continue
            path = per_case / f"{index:03}.json"
            try:
                with sftp.open(f"{REMOTE}/{results_dir}/{name}/result.json", "rb") as stream:
                    result = json.load(stream)
                assert result["world"] == len(HOST_INDICES) * 8 and result["samples"] == 25
                ledger = result["rank_ledger"]
                assert len(ledger) == len(HOST_INDICES) * 8
                assert all(rank["active_qps"] == 71 for rank in ledger)
                row = grouped_result(index, name, result)
                path.write_text(json.dumps(result), encoding="utf-8")
            except (OSError, ValueError, KeyError, AssertionError, TypeError) as error:
                if not recover:
                    raise
                emit({"index": index, "stage": "recover_result", "error_type": type(error).__name__})
                continue
            verified.append(row)
            emit({"case": row})
    return verified


def grouped_result(index, name, result):
    case = result["case"]
    sync = case["rank_sync"]
    suffix = f"-rank-sync-{sync}" if sync != "none" else ""
    hidden = case.get("hidden", 5120)
    if hidden != 5120:
        suffix += f"-h{hidden}"
    assert name == (f"clos_fullmesh-bs{case['bs']}-{case['direction']}-single-k1-db16-"
                    f"qp{QP_SPLIT[0]}_{QP_SPLIT[1]}-expert_peer-direct-sq0{suffix}")
    assert result["alignment"] == "sleep_at_same_stream"
    assert (case["scenario"], case["builder"], case["pack"], case["batch"], case["six"], case["two"],
            case["scope"], case["layout"]) == ("clos_fullmesh", "single", 1, 16, *QP_SPLIT, "expert_peer", "direct")
    payload = result["payload_bytes"]["total"]
    assert payload == (len(HOST_INDICES) * 8 - 1) * 6 * case["bs"] * (hidden + hidden // 32 if case["direction"] == "read" else 2 * hidden)
    phases = result.get("phases", [])
    assert sync in ("none", "drain")
    if sync == "none":
        assert not phases
    else:
        assert [phase["name"] for phase in phases] == ["intra_group", "inter_group"]
        assert phases[1]["payload_bytes"]["fullmesh"] == 0
        assert sum(phase["payload_bytes"]["total"] for phase in phases) == payload
    assert result.get("phase_barrier") is None
    mean = result["bandwidth_gb_s_per_rank"]["total"]["mean"]
    return [index, round(mean, 6), payload]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    if args.args_file:
        options = read_json(args.args_file)
        if options:
            assert set(options) <= {"revision", "tree"}, "测试矩阵已固定，只接受 revision/tree"
            configure_rank_groups(options["revision"], options["tree"])
    if args.dry_run:
        emit({"revision": REVISION, "tree": TREE, "ranks": 64, "group_ranks": 32,
              "aiv": 16, "clos_qps": {"six": 48, "two": 16}, "fullmesh_jetty": 7,
              "bs": BATCH_SIZES, "hidden": HIDDEN_SIZES, "directions": ["read", "write"],
              "rank_sync": ["none", "drain"], "pack": 1, "sge": 1, "m_block": 256, "topk": 6,
              "doorbell_wqes": 16, "warmup": 10, "samples": 25, "clock_transport": "mte",
              "matrix_args": MATRIX, "case_count": len(CASES), "cases": CASES})
        return 0
    logging.disable(logging.CRITICAL)
    ROOT.mkdir(parents=True, exist_ok=True)
    previous = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(previous / "urma-bench" / "ssh-deps"))
    connected = {}
    stage = "connect"
    try:
        clients = connect_hosts(connected, HOST_INDICES)
        bootstrap = credentials()[HOST_INDICES[0]][0]
        stage = "build"
        if build(clients[0], revision=REVISION, tree=TREE, branch=BRANCH, remote=REMOTE, root=ROOT,
                 build_kind="sgl", dependency_source=BASELINE_SOURCE):
            raise RuntimeError("SGL_BUILD_FAILED")
        stage = "deploy"
        report = read_json(ROOT / "host0-build.stdout.json")
        digest = report["builds"][0]["archive_sha256"]
        archive = ROOT / "sgl-runtime.tar.gz"
        with clients[0].open_sftp() as sftp:
            sftp.get_channel().settimeout(45)
            sftp.get(f"{REMOTE}/{archive.name}", str(archive))
        targets = clients[1:]
        assert sha256(archive.read_bytes()).hexdigest() == digest
        stage = "deploy"
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda client: deploy(client, archive, digest), targets))
            stage = "wait_for_cards"
            check_idle(clients, wait_seconds=0)
            stage = "benchmark"
            with (ROOT / "launch.json").open("x", encoding="utf-8") as marker:
                json.dump({"revision": REVISION, "cases": CASES}, marker)
            emit({"stage": stage, "revision": REVISION, "ranks": len(HOST_INDICES) * 8, "host_indices": HOST_INDICES, "cases": len(CASES)})
            nodes = list(pool.map(lambda pair: run_node(*pair, bootstrap), enumerate(clients)))
        stage = "collect"
        rows = collect(clients[0], nodes)
        report = {"revision": REVISION, "expected": len(CASES), "passed": len(rows),
                  "ranks": len(HOST_INDICES) * 8, "host_indices": HOST_INDICES, "qp_split": QP_SPLIT,
                  "node_exit_codes": [code for code, _ in nodes]}
        report["elapsed_us"] = []
        for index, *_ in rows:
            result = read_json(ROOT / "results" / f"{index:03}.json")
            assert result["timing"] == "same_stream_acl_events_max_rank"
            elapsed = result["slowest_rank_us"]
            report["elapsed_us"].append([index, round(elapsed["mean"], 6), round(elapsed["p50"], 6)])
        (ROOT / "summary.json").write_text(json.dumps({"summary": report, "cases": rows}), encoding="utf-8")
        report["cases"] = rows
        emit(report)
        return 0 if len(rows) == len(CASES) and all(code == 0 for code, _ in nodes) else 2
    except Exception as error:
        report = {"revision": REVISION, "stage": stage, "error_type": type(error).__name__}
        (ROOT / "failure.json").write_text(json.dumps(report), encoding="utf-8")
        emit(report)
        return 2
    finally:
        for client in connected.values():
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
