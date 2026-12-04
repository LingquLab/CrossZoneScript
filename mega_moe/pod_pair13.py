#!/usr/bin/env python3
"""运行固定候选的两 rank 功能首测；逐样本核对稀疏 CQE 计数，并保留首次失败。"""
import json
import logging
from pathlib import Path
import re
import shlex
import statistics
import time
from pod_common import connect, credentials
from pod_deploy_build import REMOTE, REVISION
from pod_hccl_qualify import mpi_run, launch


def remote_json(client, script):
    ch = launch(client, ["python3", "-c", script], 20)
    out, err = bytearray(), bytearray()
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        while ch.recv_ready(): out.extend(ch.recv(16384))
        while ch.recv_stderr_ready(): err.extend(ch.recv_stderr(16384))
        if ch.exit_status_ready() and not ch.recv_ready() and not ch.recv_stderr_ready(): break
        time.sleep(0.05)
    code = ch.recv_exit_status() if ch.exit_status_ready() else None
    assert code == 0 and not err
    return json.loads(out)


def saved_output(root, label):
    return "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in sorted(root.glob(label + "-*.log")))


def measure_read(root, label, rows, k, submit, repeats, *, cqes=1, revision=REVISION):
    text = saved_output(root, label)

    def records(name):
        return [json.loads(item) for item in re.findall(r"URMA_BENCH_" + name + r" (\{[^\n]+\})", text)]

    samples, totals, configs = records("SAMPLE"), records("TOTAL"), records("CONFIG")
    assert len(samples) == 2 * repeats and len(totals) == repeats and len(configs) == 1
    assert {(s["rank"], s["iteration"]) for s in samples} == {(r, i) for r in (0, 1) for i in range(repeats)}
    assert {t["iteration"] for t in totals} == set(range(repeats))
    config = configs[0]
    assert config["direction"] == "read" and config["submit"] == submit and config["k"] == k
    assert config["profiles"] == 0 and config["aiv"] == 1 and config["ranks"] == 2
    assert config["clock_precision_ns"] is None
    groups = (rows + k - 1) // k
    wqe = groups if submit == "coalesce" else rows
    doorbells = rows if submit == "single" else groups
    active = [s for s in samples if s["rows"]]
    assert len(active) == repeats and len({s["rank"] for s in active}) == 1
    assert all(s["rows"] == rows and s["active_aiv"] == 1 and
               (s["wqes"], s["bb"], s["doorbells"], s["cqes"]) == (wqe, wqe, doorbells, cqes) for s in active)
    assert all(not s["aligned"] and s["startDeltaNs"] is None for s in samples)
    assert all(t["cross_node_bytes"] == rows * 5280 and not t["aligned"] and
               t["start_spread_ns"] is None and t["elapsed_ns"] > 0 for t in totals)
    return {"case": label, "revision": revision, "status": "PASS", "rows": rows, "k": k, "submit": submit,
            "verified_samples_per_rank": repeats, "data_and_guard": "PASS", "clock_precision_ns": None,
            "active_rank": active[0]["rank"], "active_aiv": 1, "wqes": wqe, "bb": wqe,
            "doorbells": doorbells, "cqes": cqes, "rows_per_wqe": active[0]["rows_per_wqe"],
            "full_packet_fraction": active[0]["full_packet_fraction"],
            "cross_node_GBps_p50_unaligned": statistics.median(t["cross_node_GBps"] for t in totals),
            "elapsed_ns_p50_unaligned": statistics.median(t["elapsed_ns"] for t in totals),
            "start_spread_ns": None}


def main(*, sweep=False):
    logging.disable(logging.CRITICAL)
    root = Path.cwd() / "urma-bench" / REVISION
    prefix = "read256" if sweep else "read13"
    rows, warmups, repeats = (256, 5, 20) if sweep else (13, 3, 5)
    clients, cases = [], []
    stage, label = "prerequisites", ""
    try:
        if sweep:
            smoke = json.loads((root / "read13-cases.json").read_text(encoding="utf-8"))
            assert len(smoke) == 3 and all(row["status"] == "PASS" and row["revision"] == REVISION for row in smoke)
        stage = "password_auth"
        clients.append(connect(0))
        clients.append(connect(1))
        hosts, _, _ = credentials()
        stage = "candidate_artifact_identity"
        script = ("import json,hashlib,pathlib; r=pathlib.Path(" + repr(REMOTE) + "); "
            "s=json.loads((r/'build-summary.json').read_text()); assert s['revision']==" + repr(REVISION) + "; "
            "b=next(b for b in s['builds'] if b['profile']=='OFF'); "
            "assert all(hashlib.sha256((r/'install-off'/p).read_bytes()).hexdigest()==h for p,h in b['artifact_sha256'].items()); "
            "print(json.dumps({'revision':s['revision'],'profile':'OFF','artifacts_match':True}))")
        for index, client in enumerate(clients):
            print(json.dumps({"host_index": index, "identity": remote_json(client, script)}))
        with (root / (prefix + "-attempt.json")).open("x", encoding="utf-8") as receipt:
            json.dump({"revision": REVISION, "hosts": hosts[:2], "devices": [0, 0], "warmup": warmups,
                       "repeat": repeats, "aligned": False}, receipt)
        for k in range(1, 7) if sweep else (4,):
            for submit in ("single", "batch", "coalesce"):
                label = f"read-{rows}-k{k}-{submit}"
                stage = label + ":device_occupancy"
                script = ("import subprocess,json; p=subprocess.run(['npu-smi','info','-t','proc-mem','-i','0'],capture_output=True,timeout=8); "
                          "t=p.stdout.decode(); assert p.returncode==0 and 'No process in device.' in t and 'Process id' not in t; print(json.dumps({'device':0,'state':'idle'}))")
                for client in clients:
                    remote_json(client, script)
                port = (45400 if sweep else 45360) + len(cases) * 4
                stage = label + ":bootstrap_port"
                script = ("import socket,json; s=socket.socket(); s.bind((" + repr(hosts[0]) + "," + str(port) + ")); "
                          "s.close(); print(json.dumps({'port_available':True}))")
                remote_json(clients[0], script)
                stage = label + ":execute"
                install = REMOTE + "/install-off"
                shell = ("export LD_LIBRARY_PATH=" + shlex.quote(install + "/lib") + ':"${LD_LIBRARY_PATH:-}"; '
                    + "export TILEXR_COMM_ID=" + shlex.quote(hosts[0] + ":" + str(port)) + "; "
                    + f"export URMA_BENCH_DEVICE=0 URMA_BENCH_WARMUP={warmups} URMA_BENCH_REPEAT={repeats} URMA_BENCH_ALIGN_START=0; "
                    + "exec " + shlex.join([install + "/bin/tilexr_urma_coalesce", REMOTE + "/plans/" + label + ".json"]))
                mpi_run(clients, hosts, ["bash", "-c", shell], root, label, 180, emit=False)
                stage = label + ":validate_samples"
                case = measure_read(root, label, rows, k, submit, repeats)
                if submit == "coalesce":
                    batch = cases[-1]["cross_node_GBps_p50_unaligned"]
                    assert batch > 0
                    case["coalesce_over_batch_GBps_ratio"] = case["cross_node_GBps_p50_unaligned"] / batch
                cases.append(case)
                (root / (prefix + "-cases.json")).write_text(json.dumps(cases, indent=2), encoding="utf-8")
                print(json.dumps(case))
        return 0
    except Exception as exc:
        text = saved_output(root, label) if label else ""
        rank_lines = {}
        for rank in (0, 1):
            rank_lines[str(rank)] = [line[:300] for line in text.splitlines()
                if line.startswith(f"[{rank}]") and
                re.search(r"error|failed|mismatch|exception|timeout", line, re.I)][:6]
        result = {"revision": REVISION, "first_failure_stage": stage, "error_type": type(exc).__name__,
                  "completed_cases": len(cases), "rank_log_summary": rank_lines}
        (root / (prefix + "-failure.json")).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False))
        return 2
    finally:
        for client in clients:
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
