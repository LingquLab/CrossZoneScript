"""每个 hidden 和合包档位完成 20 项后释放卡，按要求等待并重新检查空闲。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from ipaddress import IPv4Address
from itertools import product
import json
import logging
from pathlib import Path
import statistics
import subprocess
import sys
import time

import selected_matrix as runner
from deploy import password, remote_run


PIN = "41def665f05456909aaac59c76202e3f3e26e144"
HIDDEN_SIZES = (5120, 4096, 3072, 2048, 1024, 512)
PACKS = (1, 2, 3, 4)
GROUPS = list(product(HIDDEN_SIZES, PACKS))
MODES = ("group32p", "flat64p")
CASES = list(product((32, 64, 128, 256, 512), ("read", "write"), MODES))
CASE_TIMEOUT = 180
MATRIX_TIMEOUT = len(CASES) * CASE_TIMEOUT + 120
PACK_PAUSE = 10
HIDDEN_PAUSE = 30
STAGE = Path.cwd() / "urma-64clos-pack-gated-41def66"
JOB = "/var/tmp/tilexr-urma-64clos-pack-gated-68f83e1f-41def66"
REMOTE = Path(__file__).with_suffix(".sh").read_text(encoding="utf-8")
ENTRY = "tools/urma_coalesce_bench/run_grouped_32p.py"


def validate_cli(source, bootstrap):
    for hidden, pack in GROUPS:
        run = subprocess.run(
            [sys.executable, str(source / ENTRY), "--build", ".", "--output", ".", "--node-index", "0",
             "--comm-ip", bootstrap, "--hidden", str(hidden), "--packs", str(pack), "--compare-flat", "--dry-run"],
            capture_output=True, check=True, timeout=30,
        )
        cases = [json.loads(line) for line in run.stdout.splitlines()]
        assert len(cases) == len(CASES)
        for row, (bs, direction, mode) in zip(cases, CASES):
            case = row["case"]
            assert (case["bs"], case["direction"], case["pack"]) == (bs, direction, pack)
            assert (case["hidden"], case["routing"], case["rank_group_size"]) == (hidden, "uniform", 32 if mode == "group32p" else 64)
            assert case["builder"] == "single"
            assert (case["six"], case["two"], case["aiv_cores"], case["doorbell_unit"], case["batch"]) == (48, 16, 16, "token", 16)
            assert len(row["commands"]) == 8
            flag = "--grouped-32p" if mode == "group32p" else "--flat-64p"
            assert all(command[2] == "64" and command[8] == "single"
                       and command[-2:] == [flag, str(hidden)] for command in row["commands"])


def run_node(client, index, hidden, pack, bootstrap, port):
    rc, out, err = remote_run(client, [
        "timeout", "--kill-after=10", str(MATRIX_TIMEOUT), "flock", "-n", JOB + "/matrix.lock",
        "bash", "-c", REMOTE, "grouped-pack-gated", JOB, str(hidden), str(pack), str(index),
        bootstrap, str(port), str(CASE_TIMEOUT),
    ], MATRIX_TIMEOUT + 20)
    (STAGE / f"h{hidden}-k{pack}-node{index}.log").write_bytes(out + b"\n" + err)
    return {"error": rc} if rc else json.loads(out)


def sweep(pool, hosts, secret, state, deadline):
    for slot, (hidden, pack) in enumerate(GROUPS):
        key = f"{hidden}:{pack}"
        if key in state["finished"]:
            continue
        if slot:
            delay = PACK_PAUSE if GROUPS[slot - 1][0] == hidden else HIDDEN_PAUSE
            runner.event(stage="pausing", hidden=hidden, pack=pack, seconds=delay)
            time.sleep(delay)
        last_check = None
        while True:
            if time.monotonic() + MATRIX_TIMEOUT + 40 >= deadline:
                return "no_idle_window"
            devices = list(pool.map(lambda host: runner.execute(host, secret, runner.occupancy, ""), hosts))
            idle = [node.get("busy") == [] and node.get("unknown") == [] for node in devices]
            if all(idle):
                break
            if idle != last_check:
                runner.event(stage="waiting_idle", hidden=hidden, pack=pack, idle=idle)
                last_check = idle
            time.sleep(5)
        state["pending"] = key
        runner.save(state)
        runner.event(stage="running_pack", hidden=hidden, pack=pack, idle=idle, planned=len(CASES))
        jobs = [pool.submit(runner.execute, host, secret, run_node, index, hidden, pack, hosts[0], 46000 + 100 * slot)
                for index, host in enumerate(hosts)]
        nodes = [job.result().get("rows", {}) for job in jobs]
        expected = {f"{bs}-{direction}-{pack}-{mode}" for bs, direction, mode in CASES}
        if any(set(rows) != expected for rows in nodes):
            return "pack_evidence_incomplete"
        state["finished"][key] = {
            case: result if isinstance(result, float) and all(rows[case] is True for rows in nodes[1:]) else None
            for case, result in nodes[0].items()
        }
        state["pending"] = None
        runner.save(state)
        runner.event(stage="finished_pack", hidden=hidden, pack=pack,
                     passed=sum(value is not None for value in state["finished"][key].values()))
    return "finished"


def report(status, state):
    bandwidth, failures = {}, []
    passed = 0
    finished = state.get("finished", {})
    for key, cases in finished.items():
        hidden, pack = key.split(":")
        groups = bandwidth.setdefault(hidden, {mode: [] for mode in MODES})
        for mode in MODES:
            groups[mode].extend(v for case, v in cases.items() if case.endswith("-" + mode) and v is not None)
        passed += sum(v is not None for v in cases.values())
        failures += [f"{hidden}:{case}" for case, v in cases.items() if v is None]
    means = {hidden: {mode: round(statistics.fmean(values), 3) for mode, values in groups.items() if values}
             for hidden, groups in bandwidth.items()}
    if status == "finished":
        status = "failed_cases" if failures else "passed"
    summary = dict(status=status, done_groups=len(finished), passed=passed, planned=len(CASES) * len(GROUPS),
                   failed=len(failures), first_failure=next(iter(failures), None),
                   pending=state.get("pending"), clos_mean=means)
    text = json.dumps(summary, separators=(",", ":"))
    print(text, flush=True)
    if status != "passed":
        print(text, file=sys.stderr, flush=True)
    return int(status != "passed")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    hosts = [str(IPv4Address(host)) for host in args["hosts"]]
    if len(hosts) != 8 or len(set(hosts)) != 8:
        parser.error("需要 8 个不同的节点")
    deadline = time.monotonic() + args["budget_seconds"]
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    STAGE.mkdir(exist_ok=True)
    runner.PIN, runner.STAGE, runner.JOB = PIN, STAGE, JOB
    checkpoint = STAGE / "checkpoint.json"
    identity = dict(revision=PIN, hosts=hosts)
    state = (json.loads(checkpoint.read_text(encoding="utf-8")) if checkpoint.exists()
             else {**identity, "finished": {}, "pending": None})
    if any(state[key] != value for key, value in identity.items()):
        return report("checkpoint_binding", {})
    if state["pending"]:
        return report("existing_pack_requires_evidence", state)
    if len(state["finished"]) == len(GROUPS):
        return report("finished", state)
    stage = "source"
    try:
        archive, digest = runner.bundle(hosts[0], validate_cli)
        stage = "ssh_credentials"
        secret = password()
        stage = "build"
        with ThreadPoolExecutor(max_workers=8) as pool:
            jobs = [pool.submit(runner.execute, host, secret, runner.prepare, archive, digest, index)
                    for index, host in enumerate(hosts)]
            builds = [job.result() for job in jobs]
            runner.event(stage="build", nodes=builds)
            failed = [str(index) for index, result in enumerate(builds) if result.get("exit") != 0]
            if failed:
                print("build_stages=" + json.dumps([result.get("stage", result.get("error", "unknown")) for result in builds],
                                                   separators=(",", ":")), file=sys.stderr, flush=True)
                return report("build_failed_nodes_" + "_".join(failed), state)
            stage = "sweep"
            return report(sweep(pool, hosts, secret, state, deadline), state)
    except (OSError, ValueError, RuntimeError, AssertionError, subprocess.SubprocessError, SystemExit) as error:
        runner.event(stage=stage, error=type(error).__name__)
        return report(f"{stage}_{type(error).__name__}", state)


if __name__ == "__main__":
    raise SystemExit(main())
