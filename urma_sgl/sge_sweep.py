"""在 A5 上运行混合 FullMesh/CLOS SGE 扫描，每组启动前确认全部目标卡空闲。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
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


PIN = "00698d5405ff3089ef0612efe569a271a4cd3250"
HERE = Path(__file__).parent
STAGE = Path.cwd() / "urma-sge-32p64p"
JOB = "/var/tmp/tilexr-urma-sge-68f83e1f"
HIDDEN = tuple(range(2048, 8193, 1024))
HOST_LIMIT = 135
GROUP_LIMIT = 8 * HOST_LIMIT + 90
NAP = 5
READ_WRITE_PACKS = tuple(product(("read", "write"), range(1, 5)))
REMOTE = (HERE / "sge_group.sh").read_text(encoding="utf-8")


@dataclass(frozen=True)
class Group:
    serial: int
    route_seed: int
    bs: int
    hidden: int
    nodes: int

    @property
    def name(self):
        return f"{self.serial:03d}-{self.nodes * 8}p-bs{self.bs}-h{self.hidden}-seed{self.route_seed}"

    def options(self, bootstrap):
        return [
            "--comm-ip", bootstrap, "--port", str(38000 + self.serial * 40),
            "--timeout", str(HOST_LIMIT), "--scenarios", "clos_fullmesh",
            "--bs", str(self.bs), "--hidden", str(self.hidden), "--route-seed", str(self.route_seed),
            "--directions", "read", "write", "--builders", "simt", "--packs", "1", "2", "3", "4",
            "--batches", "16", "--qps", "16:8",
        ]


def groups(seed):
    return [Group(serial, route_seed, bs, hidden, nodes)
            for serial, (route_seed, bs, hidden, nodes) in enumerate(
                product((0, seed), (256, 512, 1024), HIDDEN, (4, 8)), 1)]


def validate_cli(source, bootstrap):
    for index, (nodes, seed) in enumerate(product((4, 8), (0, 42)), 1):
        group = Group(index, seed, 1024, 8192, nodes)
        result = subprocess.run(
            [sys.executable, str(source / runner.RUNNER), "--build", ".", "--output", ".", "--dry-run",
             "--nodes", str(nodes), *group.options(bootstrap)],
            capture_output=True, check=True, timeout=30,
        )
        actual = [json.loads(line) for line in result.stdout.splitlines()]
        if len(actual) != len(READ_WRITE_PACKS):
            raise RuntimeError("dry_run_case_count")
        for entry, (direction, pack) in zip(actual, READ_WRITE_PACKS):
            validate_case(entry["case"], group, direction, pack)
            if any(command[2] != str(nodes * 8) or command[-2:] != ["8192", str(seed)]
                   for command in entry["commands"]):
                raise RuntimeError("dry_run_command")


def validate_case(case, group, direction, pack):
    expected = dict(scenario="clos_fullmesh", bs=group.bs, direction=direction, builder="simt", pack=pack,
                    batch=16, six=16, two=8, scope="expert_peer", layout="direct", sq_depth=0,
                    hidden=group.hidden, route_seed=group.route_seed)
    if case != expected:
        raise RuntimeError("case_parameters_mismatch")


def run_node(client, index, group, bootstrap):
    command = ["timeout", "--kill-after=10", str(GROUP_LIMIT), "flock", "-n",
               JOB + "/group.lock", "bash", "-c", REMOTE, "sge-sweep", JOB, group.name,
               str(index), str(group.nodes), *group.options(bootstrap)]
    rc, stdout, stderr = remote_run(client, command, GROUP_LIMIT + 20)
    if rc:
        (STAGE / f"{group.name}-node{index}.log").write_bytes(stdout + b"\n" + stderr)
        return {"remote_exit": rc}
    result = json.loads(stdout)
    (STAGE / f"{group.name}-node{index}.json").write_text(json.dumps(result), encoding="utf-8")
    return result


def group_result(group, nodes):
    if any(len(node.get("rows", {})) != len(READ_WRITE_PACKS) for node in nodes):
        return None
    results = {}
    for direction, pack in READ_WRITE_PACKS:
        key = f"{direction}{pack}"
        if not all(node["rows"].get(key, {}).get("passed") is True for node in nodes):
            results[key] = None
            continue
        row = nodes[0]["rows"][key]
        validate_case(row["case"], group, direction, pack)
        results[key] = row["bandwidth"]
    return results


def is_idle(node):
    return node.get("busy") == [] and node.get("unknown") == []


def sweep(pool, hosts, secret, matrix, state, deadline):
    for route_seed in dict.fromkeys(group.route_seed for group in matrix):
        remaining = [group for group in matrix if group.route_seed == route_seed
                     and group.name not in state["finished"]]
        last_wait = None
        while remaining:
            if time.monotonic() + GROUP_LIMIT + 40 >= deadline:
                return "waiting_for_idle"
            needed = max(group.nodes for group in remaining)
            nodes = list(pool.map(
                lambda host: runner.execute(host, secret, runner.occupancy, ""), hosts[:needed]))
            idle = [is_idle(node) for node in nodes]
            group = next((item for item in remaining if all(idle[:item.nodes])), None)
            if group is None:
                if idle != last_wait:
                    runner.event(stage="waiting_idle", route_seed=route_seed, idle=idle)
                    last_wait = idle
                time.sleep(NAP)
                continue
            last_wait = None
            state["pending"] = group.name
            runner.save(state)
            runner.event(stage="running_group", **asdict(group), idle=idle[:group.nodes])
            jobs = [pool.submit(runner.execute, host, secret, run_node, index, group, hosts[0])
                    for index, host in enumerate(hosts[:group.nodes])]
            results = group_result(group, [job.result() for job in jobs])
            if results is None:
                return "group_transport_failure"
            state["finished"][group.name] = results
            state["pending"] = None
            runner.save(state)
            runner.event(stage="finished_group", group=group.name,
                         passed=sum(value is not None for value in results.values()))
            remaining.remove(group)
            if remaining or route_seed == 0:
                time.sleep(NAP)
    return "finished"


def report(status, state, matrix):
    finished = state.get("finished", {})
    values = {}
    failures = []
    for group in matrix:
        if group.name not in finished:
            continue
        for key, result in finished[group.name].items():
            if result is None:
                failures.append(f"{group.name}:{key}")
            else:
                bucket = f"{group.nodes * 8}p_" + ("random" if group.route_seed else "balanced")
                values.setdefault(bucket, []).append(result["total"]["mean"])
    if status == "finished":
        status = "failed_cases" if failures else "passed"
    summary = dict(status=status, groups=len(finished), planned=len(matrix), passed=sum(map(len, values.values())),
                   failed=len(failures), first_failure=next(iter(failures), None), pending=state.get("pending"),
                   gb_s_per_rank={key: round(statistics.fmean(value), 3) for key, value in values.items()})
    print(json.dumps(summary, separators=(",", ":")), flush=True)
    return int(status != "passed")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    hosts = [str(IPv4Address(host)) for host in args["hosts"]]
    seed = args.get("route_seed", 42)
    if len(hosts) != 8 or len(set(hosts)) != 8 or not isinstance(seed, int) or not 0 < seed <= 0xFFFFFFFF:
        raise ValueError("invalid_matrix_arguments")
    deadline = time.monotonic() + args["budget_seconds"]
    matrix = groups(seed)
    runner.PIN = PIN
    runner.STAGE = STAGE
    runner.JOB = JOB
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    STAGE.mkdir(exist_ok=True)
    checkpoint = STAGE / "checkpoint.json"
    identity = dict(revision=PIN, hosts=hosts, seed=seed)
    state = (json.loads(checkpoint.read_text(encoding="utf-8")) if checkpoint.exists()
             else {**identity, "finished": {}, "pending": None})
    if any(state[key] != value for key, value in identity.items()):
        return report("checkpoint_binding", {}, matrix)
    if state["pending"]:
        return report("existing_group_requires_evidence", state, matrix)
    if len(state["finished"]) == len(matrix):
        return report("finished", state, matrix)
    stage = "source"
    try:
        archive, digest = runner.bundle(hosts[0], validate_cli)
        stage = "ssh_credentials"
        secret = password()
        stage = "build"
        with ThreadPoolExecutor(max_workers=8) as pool:
            builds = [pool.submit(runner.execute, host, secret, runner.prepare, archive, digest, index)
                      for index, host in enumerate(hosts)]
            status = [job.result() for job in builds]
            runner.event(stage="build", nodes=status)
            if any(node.get("exit") != 0 for node in status):
                failed = [index for index, result in enumerate(status) if result.get("exit") != 0]
                return report(f"build_failed_nodes_{'_'.join(map(str, failed))}", state, matrix)
            stage = "sweep"
            return report(sweep(pool, hosts, secret, matrix, state, deadline), state, matrix)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, SystemExit) as error:
        runner.event(stage=stage, error=type(error).__name__)
        return report(f"{stage}_{type(error).__name__}", state, matrix)


if __name__ == "__main__":
    raise SystemExit(main())
