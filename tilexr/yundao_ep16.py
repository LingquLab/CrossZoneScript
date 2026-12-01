"""Run a bounded TileXR native Combine-HT test on two inventory nodes."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations
import hashlib
import ipaddress
import json
from pathlib import Path, PureWindowsPath
import re
import shlex
import shutil
import subprocess
import tarfile
from tempfile import TemporaryDirectory
import time


def load_nodes(root):
    inventory, = root.glob("*.txt")
    keys = {path.name.casefold(): path for path in root.glob("*.pem")}
    with inventory.open("rb") as handle:
        data = handle.read(131072)
    encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    nodes = {}
    for line in data.decode(encoding, errors="replace").splitlines():
        command = re.search(r"(?i)(?:^|[ \t`])ssh(?:\.exe)?[ \t]+(.+)", line)
        if not command:
            continue
        target = re.search(r"(?:^|\s)([A-Za-z0-9_.-]+)@([A-Za-z0-9][A-Za-z0-9.-]{0,252})(?=$|[\s`])", command[1])
        identity = re.search(r"""(?:^|\s)-i\s*(?:"([^"]+)"|'([^']+)'|([^\s`]+))""", command[1])
        if not target or not identity:
            continue
        key_arg = next(part for part in identity.groups() if part)
        key = keys.get(PureWindowsPath(key_arg).name.casefold())
        port = re.search(r"(?:^|\s)-p\s*(\d{1,5})(?=$|[\s`])", command[1])
        if key:
            nodes.setdefault((target[2].lower(), int(port[1]) if port else 22), (target[1], key))
    if len(nodes) != 3:
        raise ValueError("expected_three_inventory_entries")
    return list(nodes.items())


def ssh(node, script, seconds, args=(), archive=None):
    (host, port), (username, key) = node
    trusted = Path.home() / ".ssh" / "known_hosts"
    with TemporaryDirectory(prefix="tilexr-ep16-ssh-") as temp:
        known = Path(temp) / "known_hosts"
        if trusted.is_file():
            shutil.copyfile(trusted, known)
        host_files = f'UserKnownHostsFile="{known.as_posix()}" "{(trusted.parent / "known_hosts2").as_posix()}"'
        if archive is None:
            remote = "bash -s -- " + shlex.join(args)
        else:
            remote = shlex.join(["bash", "-c", script, "seed-ep16", *args])
        command = [
            shutil.which("ssh"), "-T", "-i", str(key), "-o", "IdentitiesOnly=yes",
            "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
            "-o", host_files, "-o", "UpdateHostKeys=no", "-o", "ConnectTimeout=7",
            "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3",
            "-p", str(port), "-l", username, host, remote,
        ]
        try:
            if archive is None:
                result = subprocess.run(command, input=script.encode(), capture_output=True, timeout=seconds)
            else:
                with archive.open("rb") as stream:
                    result = subprocess.run(command, stdin=stream, capture_output=True, timeout=seconds)
        except subprocess.TimeoutExpired:
            return 124, ""
    return result.returncode, result.stdout.decode("utf-8", errors="replace")


def occupancy(text):
    covered, busy = set(), set()
    in_table = False
    for line in text.splitlines():
        if "Process id" in line and "Process name" in line:
            in_table = True
        if not in_table:
            continue
        empty = re.search(r"No running processes found in NPU\s+(\d+)", line)
        if empty:
            covered.add(int(empty[1]))
        columns = [part.strip() for part in line.split("|")[1:-1]]
        if len(columns) >= 3:
            device = columns[0].split()
            if device and device[0].isdigit() and columns[1].isdigit():
                covered.add(int(device[0]))
                busy.add(int(device[0]))
    return {"covered": sorted(covered), "busy": sorted(busy)}


def inspect(node):
    script = """export LC_ALL=C
ip -o -4 addr show scope global | awk '{print "ip=" $4}'
timeout 10 npu-smi info
"""
    code, output = ssh(node, script, 22)
    addresses = []
    for text in re.findall(r"^ip=([\d./]+)$", output, re.M):
        try:
            addresses.append(ipaddress.IPv4Interface(text))
        except ValueError:
            continue
    return {"exit": code, **occupancy(output)}, addresses


def emit(body, success):
    print(json.dumps(body, sort_keys=True), flush=True)
    return 0 if success else 1


def seed_archive(revision):
    archive = Path(f"tilexr-ep16-source-{revision}.tar.gz")
    if archive.is_file():
        return archive
    git = shutil.which("git")
    if not git:
        raise RuntimeError("git_missing")

    def git_call(*args, timeout=90):
        command = [git, "-c", "http.https://github.com/.sslVerify=false", *args]
        return subprocess.run(command, capture_output=True, check=True, timeout=timeout).stdout

    def fetch(directory, url, commit):
        git_call("init", "--bare", "-q", str(directory))
        git_call("-C", str(directory), "fetch", "--no-tags", "--depth", "1", url, commit)
        checked = git_call("-C", str(directory), "rev-parse", "FETCH_HEAD").decode().strip()
        if checked != commit:
            raise RuntimeError("revision_mismatch")
        git_call("-C", str(directory), "update-ref", "refs/heads/pinned", commit)
        git_call("-C", str(directory), "symbolic-ref", "HEAD", "refs/heads/pinned")

    with TemporaryDirectory(prefix="tilexr-ep16-git-") as temp:
        repos = Path(temp)
        source = repos / "TileXR"
        fetch(source, "https://github.com/LingquLab/TileXR.git", revision)
        for name, url in {
            "spdlog": "https://github.com/gabime/spdlog.git",
            "picojson": "https://github.com/kazuho/picojson.git",
        }.items():
            commit = git_call("-C", str(source), "ls-tree", revision, f"3rdparty/{name}").decode().split()[2]
            if not re.fullmatch(r"[a-f0-9]{40}", commit):
                raise RuntimeError("invalid_submodule_revision")
            fetch(repos / name, url, commit)
        partial = archive.with_suffix(".partial")
        with tarfile.open(partial, "w:gz") as package:
            for repo in ("TileXR", "spdlog", "picojson"):
                package.add(repos / repo, arcname=repo)
        partial.replace(archive)
    return archive


def build_nodes(nodes, settings, work, pool, indices):
    script = Path(__file__).with_name("prepare-ep16.sh").read_text(encoding="utf-8")
    archive = None
    if settings.get("seed_from_windows"):
        try:
            archive = seed_archive(settings["revision"])
        except (subprocess.CalledProcessError, subprocess.TimeoutExpired, OSError, RuntimeError) as error:
            report = {"exit": 1, "failed_stage": "windows_source_fetch", "error_type": type(error).__name__}
            if isinstance(error, subprocess.CalledProcessError):
                message = error.stderr.decode(errors="replace").lower()
                for pattern, label in [("could not resolve", "dns"), ("failed to connect", "connection"),
                                       ("proxy", "proxy"), ("repository not found", "repository_not_found")]:
                    if pattern in message:
                        report["reason"] = label
                        break
            return [{"node": index + 1, **report} for index in indices]
        digest = hashlib.sha256()
        with archive.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        checksum = digest.hexdigest()
        seed = Path(__file__).with_name("seed-ep16.sh").read_text(encoding="utf-8")

    def build(index):
        if archive is not None:
            code, _ = ssh(nodes[index], seed, 165, (work, checksum), archive=archive)
            if code != 0:
                return {"node": index + 1, "exit": code, "failed_stage": "source_upload"}
        code, output = ssh(nodes[index], script, 810, (settings["revision"], work))
        result = {"node": index + 1, "exit": code}
        for label, pattern in [
            ("failed_stage", r"[a-z_]+"), ("prepared", r"[a-f0-9]{40}"),
            ("binary_sha256", r"[a-f0-9]{64}"),
        ]:
            found = re.search(rf"^{label}=({pattern})$", output, re.M)
            if found:
                result[label] = found[1]
        return result

    return list(pool.map(build, indices))


def find_pair(nodes, inspected, idle):
    for first, second in combinations(idle, 2):
        a, b = inspected[first][1], inspected[second][1]
        addresses = list(dict.fromkeys(str(left.ip) for left in a for right in b
                                       if left.network == right.network and left.ip != right.ip))
        for address in addresses[:5]:
            code, _ = ssh(nodes[second], "timeout 4 ping -n -c 1 -W 1 \"$1\" >/dev/null 2>&1\n", 13, (address,))
            if code == 0:
                break
        else:
            continue
        return (first, second), address
    return None


def save_pair(settings, work, pair, address):
    state = {"indices": pair, "bootstrap_ip": address, "revision": settings["revision"], "work": work}
    Path(settings["run_id"] + "-state.json").write_text(json.dumps(state), encoding="utf-8")


def prepare(nodes, settings, work, pool, report):
    inspected = list(pool.map(inspect, nodes))
    report["occupancy"] = [details for details, _ in inspected]
    idle = [
        index for index, (details, _) in enumerate(inspected)
        if details["exit"] == 0 and set(details["covered"]) >= set(range(8)) and not details["busy"]
    ]
    build_only = settings.get("build_only_node")
    if build_only is not None:
        if type(build_only) is not int or not 1 <= build_only <= len(nodes):
            return emit({**report, "status": "invalid_build_node"}, False)
        results = build_nodes(nodes, settings, work, pool, [build_only - 1])
        ready = results[0]["exit"] == 0 and results[0].get("prepared") == settings["revision"]
        report.update(status="built_one_node" if ready else "prepare_failed", builds=results)
        return emit(report, ready)
    selected = find_pair(nodes, inspected, idle)
    if selected is None:
        return emit({**report, "status": "no_idle_reachable_pair"}, False)
    pair, address = selected
    report["nodes"] = [index + 1 for index in pair]
    save_pair(settings, work, pair, address)
    results = build_nodes(nodes, settings, work, pool, pair)
    ready = all(item["exit"] == 0 and item.get("prepared") == settings["revision"] for item in results)
    report.update(status="prepared" if ready else "prepare_failed", builds=results)
    return emit(report, ready)



def run_pipeline(nodes, settings, work, pool, report):
    state = json.loads(Path(settings["run_id"] + "-state.json").read_text(encoding="utf-8"))
    if state["revision"] != settings["revision"] or state["work"] != work:
        return emit({**report, "status": "prepared_revision_mismatch"}, False)
    attempt = settings.get("attempt", "pipeline-1")
    shape = settings.get("shape", "routed")
    if not re.fullmatch(r"pipeline-[0-9]{1,3}", attempt) or shape not in {"routed", "small"}:
        return emit({**report, "status": "invalid_pipeline_options"}, False)
    pair = state["indices"]
    report.update(nodes=[index + 1 for index in pair], shape=shape, iterations=3)
    observations = list(pool.map(inspect, [nodes[index] for index in pair]))
    report["occupancy"] = [details for details, _ in observations]
    if any(details["exit"] or set(details["covered"]) != set(range(8)) or details["busy"]
           for details, _ in observations):
        return emit({**report, "status": "selected_pair_not_idle"}, False)

    address = str(ipaddress.IPv4Address(state["bootstrap_ip"]))
    reserve_port = """python3 - "$1" <<'PY'
import socket
import sys
with socket.socket() as sock:
    sock.bind((sys.argv[1], 0))
    print(sock.getsockname()[1])
PY
"""
    code, output = ssh(nodes[pair[0]], reserve_port, 15, (address,))
    if code or not re.fullmatch(r"\d{4,5}", output.strip()):
        return emit({**report, "status": "cannot_select_bootstrap_port"}, False)
    bootstrap = f"{address}:{int(output.strip()) - 209}"
    script = Path(__file__).with_name("run-ep16.sh").read_text(encoding="utf-8")

    def run_node(item):
        slot, index = item
        args = (settings["revision"], work, str(slot * 8), bootstrap, attempt, shape)
        code, output = ssh(nodes[index], script, 158, args)
        exits = {int(k): int(v) for k, v in re.findall(r"^rank_exit=(\d{1,2}),(\d{1,3})$", output, re.M)}
        issues = {int(k): v for k, v in re.findall(r"^rank_issue=(\d{1,2}),([a-z_]+)$", output, re.M)}
        rounds = {}
        for line in output.splitlines():
            if not line.startswith("world=16 ") or not line.endswith("correctness=pass"):
                continue
            fields = dict(cell.split("=", 1) for cell in line.split() if "=" in cell)
            if (fields.get("mode") != "pipeline" or fields.get("dtype") != "bf16"
                    or fields.get("native") != "true" or fields.get("final_reduce_pipeline") != "1"):
                continue
            rank, round_id = int(fields["rank"]), int(fields["round"])
            rounds.setdefault(rank, set()).add(round_id)
        expected = set(range(slot * 8, slot * 8 + 8))
        passed_ranks = sorted(rank for rank in expected if exits.get(rank) == 0 and rounds.get(rank) == {0, 1, 2})
        return {
            "node": index + 1, "controller_exit": code, "rank_exits": exits, "issues": issues,
            "passed_ranks": passed_ranks,
            "rounds_by_rank": {rank: sorted(values) for rank, values in rounds.items()},
        }

    results = list(pool.map(run_node, enumerate(pair)))
    ready = all(item["controller_exit"] == 0 and len(item["passed_ranks"]) == 8 for item in results)
    report.update(status="passed" if ready else "pipeline_failed", results=results)
    return emit(report, ready)

def finish_test(nodes, settings, work, pool, report):
    prepared = settings["already_prepared_node"] - 1
    if prepared not in range(len(nodes)):
        return emit({**report, "status": "invalid_build_node"}, False)
    build_results = build_nodes(nodes, settings, work, pool, [i for i in range(len(nodes)) if i != prepared])
    report["builds"] = build_results
    runnable = {prepared}
    runnable.update(item["node"] - 1 for item in build_results
                    if item["exit"] == 0 and item.get("prepared") == settings["revision"])
    if len(runnable) < 2:
        return emit({**report, "status": "prepare_failed"}, False)

    deadline = time.monotonic() + 480
    while True:
        inspected = list(pool.map(inspect, nodes))
        report["occupancy"] = [details for details, _ in inspected]
        idle = [index for index, (details, _) in enumerate(inspected) if index in runnable
                and details["exit"] == 0 and details["covered"] == list(range(8)) and not details["busy"]]
        selected = find_pair(nodes, inspected, idle)
        if selected is not None:
            pair, address = selected
            save_pair(settings, work, pair, address)
            return run_pipeline(nodes, settings, work, pool, report)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return emit({**report, "status": "no_idle_reachable_pair"}, False)
        time.sleep(min(30, remaining))

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    opts = parser.parse_args()
    settings = json.loads(opts.args_file.read_text(encoding="utf-8"))
    if not re.fullmatch(r"[a-f0-9]{40}", settings["revision"]):
        return emit({"status": "invalid_revision"}, False)
    if not re.fullmatch(r"[a-z0-9-]{8,54}", settings["run_id"]):
        return emit({"status": "invalid_run_id"}, False)
    nodes = load_nodes(Path(settings["inventory"]))
    work = "/tmp/tilexr-ep16-" + settings["run_id"]
    with ThreadPoolExecutor(max_workers=3) as pool:
        report = {"revision": settings["revision"]}
        if settings.get("phase") == "finish":
            return finish_test(nodes, settings, work, pool, report)
        if settings.get("phase", "prepare") == "pipeline":
            return run_pipeline(nodes, settings, work, pool, report)
        return prepare(nodes, settings, work, pool, report)


if __name__ == "__main__":
    raise SystemExit(main())
