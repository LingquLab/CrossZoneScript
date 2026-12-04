"""在八机 A5 上顺序执行固定 TileXR 版本的 96 点矩阵，外部中断后原点续跑。"""

import argparse
from concurrent.futures import ThreadPoolExecutor, wait
import hashlib
from ipaddress import IPv4Address
import itertools
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import tarfile
import time

import paramiko

from deploy import connect, password, remote_run

PIN = "6e11dd554e18b42da60a7a94c57da415d38a03e1"
REPO = "https://github.com/LingquLab/TileXR.git"
HERE = Path(__file__).parent
STAGE = Path.cwd() / "urma-selected-hidden5120-scale160"
JOB = "/var/tmp/tilexr-urma-ab095ac7-hidden5120-scale160"
REMOTE = (HERE / "selected_remote.sh").read_text(encoding="utf-8")
RUNNER = "tools/urma_coalesce_bench/run.py"
DEPENDENCIES = ("3rdparty/spdlog", "3rdparty/picojson")
MATRIX = list(itertools.product(
    ("clos_fullmesh", "clos_pre_aggregated"), (256, 512, 1024),
    ("read", "write"), ("simt", "single"), (1, 2, 3, 4),
))


def git(path, *args, timeout=90):
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never"}
    process = subprocess.run(
        ["git", "-C", str(path), *args], capture_output=True, timeout=timeout, env=env,
    )
    if process.returncode:
        (STAGE / "source-error.log").write_bytes(process.stdout + b"\n" + process.stderr)
        raise RuntimeError("git_" + args[0])
    return process.stdout.decode().strip()


def name_of(case):
    scenario, bs, direction, builder, pack = case
    layout = "direct"
    if scenario == "clos_pre_aggregated":
        scenario, layout = "clos_only", "pre_aggregated"
    return f"{scenario}-bs{bs}-{direction}-{builder}-k{pack}-db16-qp16_8-expert_peer-{layout}-sq0"


def checksum(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def bundle(bootstrap, validate=None):
    source = STAGE / "source"
    source.mkdir(exist_ok=True)
    if not (source / ".git").is_dir():
        git(source, "init")
    if not (source / ".git" / "tilexr-pinned").is_file():
        git(source, "-c", "http.https://github.com/.sslVerify=false", "fetch", "--depth", "1", REPO, PIN, timeout=150)
        git(source, "checkout", "--detach", "FETCH_HEAD")
        (source / ".git" / "tilexr-pinned").write_text(PIN, encoding="ascii")
    if git(source, "rev-parse", "HEAD") != PIN:
        raise RuntimeError("source_revision")
    (validate or check_matrix)(source, bootstrap)
    archive = STAGE / "source.tar.gz"
    if archive.is_file():
        return archive, checksum(archive)
    git(source, "-c", "http.https://github.com/.sslVerify=false", "submodule", "update", "--init", "--depth", "1", "--", *DEPENDENCIES, timeout=160)
    part = archive.with_suffix(".partial")
    raw = STAGE / "source-part.tar"
    with tarfile.open(part, "w:gz", compresslevel=4) as dest:
        for path, subdir in [(source, ""), *((source / d, d) for d in DEPENDENCIES)]:
            ref = PIN if not subdir else git(source, "rev-parse", f"{PIN}:{subdir}")
            if git(path, "rev-parse", "HEAD") != ref:
                raise RuntimeError("dependency_revision")
            prefix = f"source/{subdir}/" if subdir else "source/"
            git(path, "archive", "--format=tar", f"--prefix={prefix}", f"--output={raw}", ref)
            with tarfile.open(raw) as members:
                for member in members:
                    if member.isfile():
                        with members.extractfile(member) as stream:
                            dest.addfile(member, stream)
                    elif not member.isdir():
                        raise RuntimeError("source_archive_member")
    part.replace(archive)
    return archive, checksum(archive)


def check_matrix(source, bootstrap):
    dry = subprocess.run(
        [sys.executable, str(source / RUNNER), "--build", ".", "--output", ".",
         "--dry-run", "--nodes", "8", "--comm-ip", bootstrap, "--scenarios",
         "clos_fullmesh", "clos_pre_aggregated", "--qps", "16:8", "--batches", "16",
         "--bs", "256", "512", "1024", "--directions", "read", "write",
         "--builders", "simt", "single", "--packs", "1", "2", "3", "4"],
        capture_output=True, check=True, timeout=20,
    )
    actual = [json.loads(line)["case"] for line in dry.stdout.splitlines()]
    expected = [
        dict(scenario="clos_only" if scenario == "clos_pre_aggregated" else scenario,
             bs=bs, direction=direction, builder=builder, pack=pack, batch=16, six=16, two=8,
             scope="expert_peer", layout="pre_aggregated" if scenario == "clos_pre_aggregated" else "direct",
             sq_depth=0)
        for scenario, bs, direction, builder, pack in MATRIX
    ]
    if len(expected) != 96 or actual != expected:
        raise RuntimeError("matrix_mismatch")


def prepare(client, archive, digest, node):
    rc, _, _ = remote_run(client, ["mkdir", "-p", "-m", "700", "--", JOB], 12)
    if rc:
        return {"node": node, "stage": "mkdir", "exit": rc}
    rc, _, _ = remote_run(client, ["test", "-s", JOB + "/archive-sha256.txt"], 12)
    if rc:
        with client.open_sftp() as sftp:
            sftp.get_channel().settimeout(40)
            sftp.put(str(archive), JOB + "/source.tar.gz")
            with sftp.open(JOB + "/build.sh", "wb") as remote:
                remote.write((HERE / "selected_build.sh").read_text(encoding="utf-8").encode())
    rc, out, err = remote_run(
        client, ["timeout", "--kill-after=10", "550", "flock", "-n", JOB + "/build.lock",
                 "bash", "-c", REMOTE, "selected", "build", JOB, digest], 570,
    )
    (STAGE / f"build-{node}.log").write_bytes(out + b"\n" + err)
    stage = next((line for line in reversed(out.decode(errors="replace").splitlines())
                  if re.fullmatch(r"(?:built|built_existing|stage=[a-z_]+(?: exit=\d+)?)", line)), "build")
    return {"node": node, "stage": stage, "exit": rc}


def execute(host, secret, fn, *args):
    try:
        with paramiko.SSHClient() as client:
            connect(client, host, secret)
            client.get_transport().set_keepalive(20)
            return fn(client, *args)
    except (OSError, ValueError, paramiko.SSHException) as exc:
        return {"status": "unreachable", "error": type(exc).__name__}


def occupancy(client, own):
    rc, out, _ = remote_run(
        client, ["timeout", "11", "bash", "-c", REMOTE, "selected", "occupancy", JOB, own], 14,
    )
    lines = re.findall(rb"(?m)^([0-7]) (idle|busy|unknown)$", out)
    devices = {int(index): state.decode() for index, state in lines}
    if rc or len(lines) != 8 or len(devices) != 8:
        devices = {}
    return {state: [index for index in range(8) if devices.get(index, "unknown") == state]
            for state in ("busy", "unknown")}


def collect(client, index, label, name, options=None):
    action = "read" if options is None else "run"
    command = ["timeout", "--kill-after=10", "165", "flock", "-n", "-E", "75",
               JOB + "/case.lock", "bash", "-c", REMOTE, "selected", action, JOB, label, name, str(index)]
    rc, out, err = remote_run(client, command + (options or []), 180)
    if rc:
        if rc != 75:
            (STAGE / f"{label}-{index}.log").write_bytes(out + b"\n" + err)
        return {"status": "locked" if rc == 75 else "remote_exit", "exit": rc}
    return json.loads(out)


def save(state):
    destination = STAGE / "checkpoint.json"
    temporary = destination.with_suffix(".partial")
    temporary.write_text(json.dumps(state, separators=(",", ":")), encoding="utf-8")
    temporary.replace(destination)


def event(**data):
    with (STAGE / "progress.jsonl").open("a", encoding="utf-8") as log:
        log.write(json.dumps({"utc_epoch": int(time.time()), **data}, separators=(",", ":")) + "\n")


def has_busy(rows):
    return any(row.get("busy") for row in rows)


def interrupted(rows):
    return any(row.get("exit") in (130, 143)
               or row.get("launcher_exit") in (130, 143)
               or any(code in (-2, -15) for code in row.get("rank_exit") or [])
               for row in rows)


def options_for(case, bootstrap, port):
    scenario, bs, direction, builder, pack = case
    return ["--nodes", "8", "--comm-ip", bootstrap, "--port", str(port), "--timeout", "135",
            "--scenarios", scenario, "--bs", str(bs), "--directions", direction,
            "--builders", builder, "--packs", str(pack), "--batches", "16", "--qps", "16:8"]


def run_matrix(hosts, secret, state, deadline, check_before_case=True):
    with ThreadPoolExecutor(max_workers=8) as launches, ThreadPoolExecutor(max_workers=8) as probes:
        def fanout(pool, function, *args):
            return [pool.submit(execute, host, secret, function, *args) for host in hosts]

        def inspect(own):
            return [f.result() for f in fanout(probes, occupancy, own)]

        previous = None
        while len(state["completed"]) < len(MATRIX):
            if time.monotonic() + 200 >= deadline:
                return "waiting_deadline"
            number = len(state["completed"]) + 1
            case = MATRIX[number - 1]
            name = name_of(case)
            current = state["pending"]
            recovered = current is not None
            if not recovered:
                if check_before_case or state.get("wait_after_interrupt"):
                    rows = inspect("")
                    if any(row.get("busy") or row.get("unknown") or row.get("status") for row in rows):
                        if rows != previous:
                            event(stage="waiting_idle", case=number, nodes=rows)
                            previous = rows
                        time.sleep(5)
                        continue
                    previous = None
                    state.pop("wait_after_interrupt", None)
                state["attempt"] += 1
                attempt = state["attempt"]
                label = f"{number:03d}-{attempt:05d}"
                state["pending"] = {"case": number, "label": label, "busy": False}
                save(state)
                event(stage="running", case=number, label=label, name=name)
                port = 31000 + 4 * (attempt % 7500)
                options = options_for(case, hosts[0], port)
                futures = [launches.submit(execute, host, secret, collect, i, label, name, options)
                           for i, host in enumerate(hosts)]
                while check_before_case and wait(futures, timeout=3).not_done:
                    if has_busy(inspect(JOB + "/build/urma_sgl/urma_bench")):
                        if not state["pending"]["busy"]:
                            state["pending"]["busy"] = True
                            save(state)
                            event(stage="foreign_occupancy", case=number, label=label)
                results = [future.result() for future in futures]
            else:
                label = current["label"]
                results = []
            transport_interrupted = not results or any(row["status"] in ("locked", "unreachable") for row in results)
            if transport_interrupted:
                reads = [probes.submit(execute, host, secret, collect, i, label, name)
                         for i, host in enumerate(hosts)]
                results = [f.result() for f in reads]
                if any(row["status"] in ("locked", "unreachable") for row in results):
                    time.sleep(5)
                    continue

            if all(row["status"] == "passed" for row in results):
                state["completed"].append({"case": number, "name": name, "attempt": label,
                                           **{key: results[0][key] for key in
                                              ("bandwidth_gb_s_per_rank", "alignment")}})
                event(stage="passed", case=number, label=label)
            else:
                failed_validation = any(row.get("validation_failed") for row in results)
                busy = not failed_validation and (state["pending"]["busy"] or has_busy(inspect("")))
                lost_launch = transport_interrupted and any(row["status"] == "incomplete" for row in results)
                retry = not failed_validation and (busy or interrupted(results) or lost_launch)
                detail = {"case": number, "name": name, "attempt": label,
                          "reason": "occupancy" if busy else "external_interrupt", "nodes": results}
                if not retry:
                    state["failure"] = {**detail, "reason": "test_failure_or_unconfirmed_interrupt"}
                    save(state)
                    return "failed"
                state["interruptions"] += 1
                state["wait_after_interrupt"] = True
                event(stage="retry_when_idle", **detail)
            state["pending"] = None
            save(state)
    return "passed"


def main(handoff=None):
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    hosts = [str(IPv4Address(host)) for host in args["hosts"]]
    if len(hosts) != 8 or len(set(hosts)) != 8:
        parser.error("require eight distinct hosts")
    deadline = time.monotonic() + args["budget_seconds"]
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    STAGE.mkdir(exist_ok=True)
    path = STAGE / "checkpoint.json"
    state = json.loads(path.read_text()) if path.exists() else {
        "revision": PIN, "hosts": hosts, "attempt": 0, "completed": [], "pending": None, "interruptions": 0,
    }
    if state["revision"] != PIN or state["hosts"] != hosts:
        raise RuntimeError("checkpoint_binding")
    if state.get("failure"):
        report = {"status": "failed", "completed": len(state["completed"]), "failure": state["failure"]}
        print(json.dumps(report, separators=(",", ":")), file=sys.stderr)
        return 1
    archive, digest = bundle(hosts[0])
    secret = password()
    with ThreadPoolExecutor(max_workers=8) as pool:
        tasks = [pool.submit(execute, host, secret, prepare, archive, digest, i)
                 for i, host in enumerate(hosts)]
        builds = [task.result() for task in tasks]
    if any(row.get("exit") != 0 for row in builds):
        print(json.dumps({"revision": PIN, "stage": "build", "nodes": builds}), file=sys.stderr)
        return 1
    if handoff is not None:
        state = handoff(path, hosts, deadline)
    check_before_case = handoff is None and args.get("check_before_case", True)
    event(stage="ready", count=len(MATRIX), check_before_case=check_before_case, revision=PIN)
    status = "failed" if state.get("failure") else run_matrix(
        hosts, secret, state, deadline, check_before_case=check_before_case,
    )
    report = {"revision": PIN, "workspace": JOB, "status": status, "planned": len(MATRIX),
              "completed": len(state["completed"]), "occupancy_or_external_retries": state["interruptions"]}
    if status == "passed":
        report["total_mean_gb_s_per_rank_by_case"] = [
            round(row["bandwidth_gb_s_per_rank"]["total"]["mean"], 6) for row in state["completed"]
        ]
    elif state.get("failure"):
        report["failure"] = state["failure"]
    if status == "waiting_deadline":
        report["next_case"] = len(state["completed"]) + 1
    print(json.dumps(report, separators=(",", ":")), file=sys.stdout if status == "passed" else sys.stderr)
    return int(status != "passed")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        reason = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
        raise SystemExit(f"selected_runner={reason}") from None
