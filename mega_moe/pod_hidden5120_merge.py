#!/usr/bin/env python3
"""运行 TileXR README 中的前 48 个 EP64 Token 合包用例。"""
from collections import Counter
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

REVISION = "6e11dd554e18b42da60a7a94c57da415d38a03e1"
TREE = "881bdf1093f8c9ca2971e468278bbf7275bc0d23"
BRANCH = "codex/urma-hidden5120-scale160"
ROOT = Path.cwd() / "urma-bench" / REVISION / "pod-hidden5120-merge"
BASELINE_SOURCE = ROOT / "source-git"
REMOTE = "/tmp/mega-moe-ceab9981-sgl-" + REVISION[:8]
MATRIX = ["--scenarios", "clos_fullmesh", "--qps", "16:8", "--batches", "16",
          "--bs", "256", "512", "1024", "--directions", "read", "write",
          "--builders", "simt", "single", "--packs", "1", "2", "3", "4"]
CASES = [
    f"clos_fullmesh-bs{bs}-{direction}-{builder}-k{pack}-db16-qp16_8-expert_peer-direct-sq0"
    for bs, direction, builder, pack in product((256, 512, 1024), ("read", "write"), ("simt", "single"), range(1, 5))
]
CASE_TIMEOUT = 300
RUN_TIMEOUT = len(CASES) * (CASE_TIMEOUT + 5) + 30
PORT = 48500
DEVICE_BARRIER_MATRIX = False
HIDDEN_SWEEP = False
HOST_INDICES = tuple(range(8))
QP_SPLIT = (16, 8)


def configure_rank_groups(revision, tree, device_barrier=False, large_batch=False, hidden_sweep=False,
                          host_indices=tuple(range(8)), qp_split=(16, 8)):
    global REVISION, TREE, BRANCH, ROOT, REMOTE, MATRIX, CASES, RUN_TIMEOUT, PORT
    global DEVICE_BARRIER_MATRIX, HIDDEN_SWEEP, HOST_INDICES, QP_SPLIT
    HIDDEN_SWEEP = hidden_sweep
    HOST_INDICES = tuple(host_indices)
    QP_SPLIT = tuple(qp_split)
    assert len(HOST_INDICES) in (6, 8) and len(set(HOST_INDICES)) == len(HOST_INDICES)
    assert all(0 <= host < 8 for host in HOST_INDICES)
    assert QP_SPLIT in ((16, 8), (48, 16))
    assert hidden_sweep or (len(HOST_INDICES) == 8 and QP_SPLIT == (16, 8))
    assert re.fullmatch(r"[0-9a-f]{40}", revision) and re.fullmatch(r"[0-9a-f]{40}", tree)
    assert not large_batch or device_barrier
    REVISION, TREE = revision, tree
    BRANCH = "codex/urma-hidden5120-scale160-followup"
    ROOT = Path.cwd() / "urma-bench" / REVISION / "pod-hidden5120-rank-groups-single"
    REMOTE = "/tmp/mega-moe-ceab9981-rank-groups-single-" + REVISION[:8]
    batch_sizes = (64, 128, 32, 256) if device_barrier else (256, 512, 1024)
    if large_batch:
        batch_sizes = (512, 1024)
        ROOT = ROOT.with_name("pod-hidden5120-rank-groups-large")
        REMOTE = "/tmp/mega-moe-ceab9981-rank-groups-large-" + REVISION[:8]
    DEVICE_BARRIER_MATRIX = device_barrier
    modes = ("none", "global") if device_barrier else ("global", "card")
    MATRIX = [*MATRIX[:MATRIX.index("--bs")], "--bs", *(str(bs) for bs in batch_sizes),
              "--directions", "read", "write", "--builders", "single", "--packs", "1",
              "--rank-sync", *modes]
    CASES = [
        f"clos_fullmesh-bs{bs}-{direction}-single-k1-db16-qp16_8-expert_peer-direct-sq0"
        + (f"-rank-sync-{sync}" if sync != "none" else "")
        for bs, direction, sync in product(batch_sizes, ("read", "write"), modes)
    ]
    if hidden_sweep:
        hidden_sizes = (2048, 2560, 3584, 4096, 5120, 7168, 8192, 10240)
        ROOT = ROOT.with_name("pod-hidden-size-sweep")
        REMOTE = "/tmp/mega-moe-ceab9981-hidden-sweep-" + REVISION[:8]
        MATRIX = [*MATRIX[:MATRIX.index("--bs")], "--bs", "64", "128",
                  "--directions", "read", "write", "--builders", "single", "--packs", "1",
                  "--hidden", *(str(h) for h in hidden_sizes), "--rank-sync", "none", "drain"]
        MATRIX[MATRIX.index("--qps") + 1] = f"{QP_SPLIT[0]}:{QP_SPLIT[1]}"
        CASES = [
            f"clos_fullmesh-bs{bs}-{direction}-single-k1-db16-qp{QP_SPLIT[0]}_{QP_SPLIT[1]}-expert_peer-direct-sq0"
            + ("-rank-sync-drain" if sync == "drain" else "")
            + (f"-h{hidden}" if hidden != 5120 else "")
            for bs, direction, hidden, sync in product((64, 128), ("read", "write"), hidden_sizes, ("none", "drain"))
        ]
    RUN_TIMEOUT = len(CASES) * (CASE_TIMEOUT + 5) + 30
    PORT = 49100 if device_barrier else 48650
    if large_batch:
        PORT = 49200
    if hidden_sweep:
        PORT = 49300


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
            path = per_case / (f"{index:02}.json" if "--rank-sync" in MATRIX else f"{name}.json")
            try:
                with sftp.open(f"{REMOTE}/{results_dir}/{name}/result.json", "rb") as stream:
                    result = json.load(stream)
                assert result["world"] == len(HOST_INDICES) * 8 and result["samples"] == 25
                ledger = result["rank_ledger"]
                assert len(ledger) == len(HOST_INDICES) * 8
                if QP_SPLIT == (48, 16):
                    assert all(rank["active_qps"] == 71 for rank in ledger)
                stats = result["bandwidth_gb_s_per_rank"]
                case = result["case"]
                if HIDDEN_SWEEP or DEVICE_BARRIER_MATRIX or case.get("rank_sync") in ("global", "card", "drain"):
                    row = grouped_result(index, name, result)
                    path.write_text(json.dumps(result), encoding="utf-8")
                    verified.append(row)
                    continue
                assert "-rank-sync-" not in name
                path.write_text(json.dumps(result), encoding="utf-8")
            except (OSError, ValueError, KeyError, AssertionError, TypeError) as error:
                if not recover:
                    raise
                emit({"index": index, "stage": "recover_result", "error_type": type(error).__name__})
                continue
            row = {
                "index": index, **result["case"], "alignment": result["alignment"],
                "samples": result["samples"], "payload_bytes": result["payload_bytes"],
                "p50_GBps_per_rank": {plane: values["p50"] for plane, values in stats.items()},
                "slowest_rank_us_p50": result["slowest_rank_us"]["p50"],
                "pack_histogram": result["pack_histogram"], "doorbells": result["doorbells"],
                "clos_qp_group_bytes": result["clos_qp_group_bytes"],
                "active_qps_rank_counts": dict(Counter(rank["active_qps"] for rank in ledger)),
            }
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
    if sync == "none":
        assert (DEVICE_BARRIER_MATRIX or HIDDEN_SWEEP) and not phases
    else:
        assert [phase["name"] for phase in phases] == ["intra_group", "inter_group"]
        assert phases[1]["payload_bytes"]["fullmesh"] == 0
        assert sum(phase["payload_bytes"]["total"] for phase in phases) == payload
    phase_means = [round(phase["bandwidth_gb_s_per_rank"]["total"]["mean"], 6) for phase in phases
                   if "bandwidth_gb_s_per_rank" in phase]
    barrier = result.get("phase_barrier")
    assert barrier is None or (sync == "global" and barrier == "device_all_to_all")
    if DEVICE_BARRIER_MATRIX:
        assert (barrier == "device_all_to_all") == (sync == "global")
    assert len(phase_means) == (2 if sync == "global" and barrier is None else 0)
    mean = result["bandwidth_gb_s_per_rank"]["total"]["mean"]
    return [index, round(mean, 6), payload, *phase_means]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path)
    args = parser.parse_args()
    large_batch = False
    hidden_sweep = False
    if args.args_file:
        options = read_json(args.args_file)
        if options:
            large_batch = options.get("large_batch", False)
            hidden_sweep = options.get("hidden_sweep", False)
            configure_rank_groups(options["revision"], options["tree"], options.get("device_barrier", False),
                                  large_batch, hidden_sweep, options.get("host_indices", list(range(8))),
                                  options.get("qp_split", [16, 8]))
    logging.disable(logging.CRITICAL)
    ROOT.mkdir(parents=True, exist_ok=True)
    previous = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(previous / "urma-bench" / "ssh-deps"))
    connected = {}
    stage = "connect"
    try:
        clients = connect_hosts(connected, HOST_INDICES)
        bootstrap = credentials()[HOST_INDICES[0]][0]
        prior = ROOT.with_name("pod-hidden5120-rank-groups-single")
        if large_batch and (prior / "host0-build.stdout.json").is_file():
            stage = "reuse_build"
            report = read_json(prior / "host0-build.stdout.json")
            assert report["revision"] == REVISION and report["tree"] == TREE and report["status"] == "PASS"
            digest = report["builds"][0]["archive_sha256"]
            archive = prior / "sgl-runtime.tar.gz"
            (ROOT / "host0-build.stdout.json").write_text(json.dumps(report), encoding="utf-8")
            targets = clients
        else:
            stage = "build"
            dependency_source = BASELINE_SOURCE if "--rank-sync" in MATRIX else None
            if build(clients[0], revision=REVISION, tree=TREE, branch=BRANCH, remote=REMOTE, root=ROOT,
                     build_kind="sgl", dependency_source=dependency_source):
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
            check_idle(clients, wait_seconds=0 if hidden_sweep else 900)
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
        if large_batch or hidden_sweep:
            report["elapsed_us"] = []
            report["barrier_us"] = []
            for index, *_ in rows:
                result = read_json(ROOT / "results" / f"{index:02}.json")
                assert result["timing"] == "same_stream_acl_events_max_rank"
                elapsed = result["slowest_rank_us"]
                report["elapsed_us"].append([index, round(elapsed["mean"], 6), round(elapsed["p50"], 6)])
                if result["case"]["rank_sync"] == "global":
                    assert result["barrier_timing"] == "block0_before_local_sync_to_global_release"
                    barrier = result["barrier_max_rank_us"]
                    mean_rank = result["barrier_mean_rank_us"]
                    report["barrier_us"].append([index, round(barrier["mean"], 6),
                                                 round(barrier["p50"], 6), round(mean_rank["mean"], 6)])
        (ROOT / "summary.json").write_text(json.dumps({"summary": report, "cases": rows}), encoding="utf-8")
        if "--rank-sync" in MATRIX:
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
