#!/usr/bin/env python3
"""运行 EP64 直传 READ 的 BS=256、K=1～4 合包对照。"""
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from hashlib import sha256
import json
import logging
from pathlib import Path
import re
import shlex
import statistics
import subprocess
import sys
import time

from pod_common import connect, credentials
from pod_ep64_status import REMOTE as OCCUPANCY
from pod_hccl_qualify import mpi_run
from pod_read_one_wqe import remote_json
from pod_simt_ub_read_run import REVISION, ROOT as PRIOR

ROOT = Path.cwd() / "urma-bench" / REVISION / "ep64-direct-expert-peer-bs256"
REMOTE = "/tmp/mega-moe-ceab9981-ep64-" + REVISION[:8]
FIXTURE = Path(__file__).with_name("ep64-t256-e384-top6-uniform.json")
REPEATS = 20
CASES = [(k, submit) for k in (1, 2, 3, 4) for submit in ("batch", "coalesce")]


def prepare_plans(root=ROOT, scope="expert_peer", fixture=FIXTURE):
    source = PRIOR / "source-git"
    current = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=source, timeout=15).decode().strip()
    assert current == REVISION
    planner = source / "tools" / "urma_coalesce_bench" / "plan.py"
    input_id = sha256(fixture.read_bytes()).hexdigest()
    plans = {}
    for k, submit in CASES:
        name = f"k{k}-{submit}.json"
        path = root / name
        result = subprocess.run([sys.executable, str(planner), "--routes", str(fixture), "--direction", "read",
            "--scope", scope, "--layout", "direct", "--intra", "skip", "--ranks-per-node", "8",
            "--k", str(k), "--aiv", "1", "--six-port", "0", "--groups-per-db", "1",
            "--submit", submit, "--output", str(path)], capture_output=True, timeout=60)
        if result.returncode:
            (root / "planner-error.log").write_bytes(result.stderr)
            raise RuntimeError("PLAN_GENERATION_FAILED")
        doc = json.loads(path.read_text(encoding="utf-8"))
        assert doc["world_size"] == 64 and doc["input_id"] == input_id
        plans[name] = doc
    for k in range(1, 5):
        a, b = (plans[f"k{k}-{submit}.json"] for submit in ("batch", "coalesce"))
        assert {key: value for key, value in a.items() if key != "submit"} == {
            key: value for key, value in b.items() if key != "submit"}
    return plans


def deploy(client, files, expected, archive_sha):
    with client.open_sftp() as sftp:
        sftp.get_channel().settimeout(45)
        try:
            sftp.stat(REMOTE)
        except FileNotFoundError:
            sftp.mkdir(REMOTE, mode=0o700)
        sftp.put(str(PRIOR / "runtime.tar.gz"), REMOTE + "/runtime.tar.gz")
        for name in files:
            sftp.put(str(ROOT / name), f"{REMOTE}/{name}")
    check = f"""import hashlib, json, subprocess
from pathlib import Path
root = Path({REMOTE!r})
def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()
archive = root / 'runtime.tar.gz'
assert digest(archive) == {archive_sha!r}
subprocess.run(['tar','-xzf',str(archive),'-C',str(root)], check=True, timeout=45)
for name, checksum in {expected!r}.items():
    assert digest(root / 'install-off' / name) == checksum
for name, checksum in {files!r}.items():
    assert digest(root / name) == checksum
print(json.dumps({{'identity': 'PASS'}}))
"""
    assert remote_json(client, check, timeout=65) == {"identity": "PASS"}


def check_idle(clients, wait_seconds=0):
    deadline = time.monotonic() + wait_seconds
    previous = None
    next_update = 0
    with ThreadPoolExecutor(max_workers=8) as pool:
        while True:
            states = list(pool.map(partial(remote_json, script=OCCUPANCY, cann=False, timeout=25), clients))
            assert len(states) == len(clients) and all(len(cards) == 8 for cards in states)
            occupied = [[i, d, s] for i, cards in enumerate(states) for d, s in enumerate(cards) if s != "idle"]
            if not occupied:
                return
            now = time.monotonic()
            if wait_seconds > 120:
                if now >= next_update or now >= deadline:
                    busy = sum(state == "busy" for _, _, state in occupied)
                    print(json.dumps({"busy_cards": busy, "unknown_cards": len(occupied) - busy}), flush=True)
                    next_update = now + 30
            elif occupied != previous:
                print(json.dumps({"occupied": occupied}), flush=True)
                previous = occupied
            remaining = deadline - now
            if remaining <= 0:
                raise RuntimeError("NOT_ALL_64_CARDS_IDLE")
            time.sleep(min(5, remaining))


def main_log(label, root=ROOT):
    return (root / f"{label}-main.stdout.log").read_text(encoding="utf-8", errors="replace")


def records(text, marker):
    return [json.loads(value) for value in re.findall(re.escape(marker) + r" (\{[^\n]+\})", text)]


def measure(label, plan, root=ROOT):
    text = main_log(label, root)
    config, = records(text, "URMA_BENCH_CONFIG")
    samples = records(text, "URMA_BENCH_SAMPLE")
    totals = records(text, "URMA_BENCH_TOTAL")
    assert all(config[key] == plan[key] for key in ("direction", "scope", "layout", "input_id", "submit", "k", "aiv"))
    assert config["ranks"] == 64 and config["clock_precision_ns"] is not None and config["profiles"] == 0
    assert len(samples) == REPEATS * 64 and len(totals) == REPEATS
    assert {(row["iteration"], row["rank"]) for row in samples} == {
        (iteration, rank) for iteration in range(REPEATS) for rank in range(64)}
    rows_per_rank = [sum(task[3] for worker in rank["workers"] for task in worker) for rank in plan["ranks"]]
    expected_bytes = sum(rows_per_rank) * plan["payload_bytes"]
    for row in samples:
        assert row["rows"] == rows_per_rank[row["rank"]] and row["aligned"]
    totals.sort(key=lambda row: row["iteration"])
    assert [row["iteration"] for row in totals] == list(range(REPEATS))
    assert all(row["aligned"] and row["cross_node_bytes"] == expected_bytes and row["intra_node_bytes"] == 0
               and row["start_spread_ns"] is not None for row in totals)
    first = [sample for sample in samples if sample["iteration"] == 0]
    return {"k": plan["k"], "submit": plan["submit"], "samples": REPEATS, "cross_node_bytes": expected_bytes,
            "clock_precision_ns": config["clock_precision_ns"],
            "aggregate_GBps_p50": statistics.median(row["cross_node_GBps"] for row in totals),
            "elapsed_ns_p50": statistics.median(row["elapsed_ns"] for row in totals),
            "start_spread_ns_p50": statistics.median(float(row["start_spread_ns"]) for row in totals),
            "start_spread_ns_max": max(float(row["start_spread_ns"]) for row in totals),
            **{key: sum(sample[key] for sample in first) for key in ("wqes", "doorbells", "cqes")}}


def run_case(clients, hosts, label, root, *, clock_transport, port, plan_name=None):
    install = REMOTE + "/install-off"
    env = {"TILEXR_COMM_ID": f"{hosts[0]}:{port}", "TILEXR_UDMA_ATTACH_EXISTING_RA": "1",
           "TILEXR_ENABLE_RDMA": "1", "TILEXR_RDMA_MODE": "aiv", "TILEXR_CLOCK_TRANSPORT": clock_transport,
           "URMA_BENCH_ALIGN_START": "1", "URMA_BENCH_WARMUP": "5", "URMA_BENCH_REPEAT": str(REPEATS)}
    shell = "export LD_LIBRARY_PATH=" + shlex.quote(install + "/lib") + ':"${LD_LIBRARY_PATH:-}"; '
    shell += "export " + " ".join(f"{name}={shlex.quote(value)}" for name, value in env.items()) + "; "
    shell += 'export URMA_BENCH_DEVICE=$((PMI_RANK % 8)); exec '
    plan_name = plan_name or f"{label}.json"
    shell += shlex.join([install + "/bin/tilexr_urma_coalesce", f"{REMOTE}/{plan_name}"])
    mpi_run(clients, hosts, ["bash", "-c", shell], root, label, seconds=275, emit=False, ppn=8)


def main():
    logging.disable(logging.CRITICAL)
    ROOT.mkdir(parents=True, exist_ok=True)
    old = Path.cwd().parent / "9892bfb4-9139-485f-b1c8-82657febd9e8"
    sys.path.insert(0, str(old / "urma-bench" / "ssh-deps"))
    clients = []
    stage = "prior_artifact"
    label = ""
    try:
        assert not (ROOT / "run-attempt.json").exists()
        build = json.loads((PRIOR / "host0-build.stdout.json").read_text(encoding="utf-8"))
        archive = json.loads((PRIOR / "runtime-prepare.stdout.json").read_text(encoding="utf-8"))
        assert build["revision"] == archive["revision"] == REVISION and build["status"] == archive["status"] == "PASS"
        archive_sha = archive["archive_sha256"]
        assert sha256((PRIOR / "runtime.tar.gz").read_bytes()).hexdigest() == archive_sha
        expected = next(row["artifact_sha256"] for row in build["builds"] if row["profile"] == "OFF")
        stage = "plan"
        plans = prepare_plans()
        files = {name: sha256((ROOT / name).read_bytes()).hexdigest() for name in plans}
        stage = "connect"
        hosts = credentials()[0]
        with ThreadPoolExecutor(max_workers=8) as pool:
            clients = list(pool.map(connect, range(8)))
        stage = "device_occupancy"
        check_idle(clients)
        stage = "deploy"
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(partial(deploy, files=files, expected=expected, archive_sha=archive_sha), clients))
        stage, label = "cpu_rank_mapping", "cpu-mpi"
        code = ("import json,os,socket; rank=int(os.environ['PMI_RANK']); "
                "device=int(os.environ.get('MPI_LOCALRANKID',rank%8)); "
                "assert int(os.environ['PMI_SIZE'])==64 and device==rank%8; "
                "print('MPI_RANK '+json.dumps({'rank':rank,'device':device,'host':socket.gethostname()}),flush=True)")
        mpi_run(clients, hosts, ["python3", "-c", code], ROOT, label, seconds=45, emit=False, ppn=8)
        seen = sorted(records(main_log(label), "MPI_RANK"), key=lambda row: row["rank"])
        assert [row["rank"] for row in seen] == list(range(64))
        assert len({row["host"] for row in seen[::8]}) == 8
        assert all(row["host"] == seen[(row["rank"] // 8) * 8]["host"] for row in seen)
        print(json.dumps({"ranks": 64, "pod_count": 8, "rank_mapping": "PASS", "revision": REVISION}))
        stage = "occupancy_before_launch"
        check_idle(clients)
        with (ROOT / "run-attempt.json").open("x", encoding="utf-8") as marker:
            json.dump({"revision": REVISION, "plans": files, "ranks": 64}, marker)
        results = []
        for index, (k, submit) in enumerate(CASES):
            label = f"k{k}-{submit}"
            if index:
                stage = "occupancy_before_case"
                check_idle(clients)
            stage = "benchmark"
            run_case(clients, hosts, label, ROOT, clock_transport="rdma", port=46100 + index * 4)
            stage = "validate"
            row = measure(label, plans[label + ".json"])
            results.append(row)
            (ROOT / "ep64-results.json").write_text(json.dumps(results), encoding="utf-8")
            print(json.dumps({"case": row}), flush=True)
        return 0
    except Exception as exc:
        codes = re.findall(r"status=(-?\d+)", main_log(label)) if label and (ROOT / f"{label}-main.stdout.log").exists() else []
        report = {"stage": stage, "case": label, "error": type(exc).__name__, "device_status_codes": sorted(set(codes))}
        (ROOT / "ep64-failure.json").write_text(json.dumps(report), encoding="utf-8")
        print(json.dumps(report))
        return 2
    finally:
        for client in clients:
            client.close()


if __name__ == "__main__":
    raise SystemExit(main())
