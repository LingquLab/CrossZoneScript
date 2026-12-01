"""Run a bounded TileXR native Combine-HT test on two inventory nodes."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations
import ipaddress
import json
from pathlib import Path, PureWindowsPath
import re
import shlex
import shutil
import subprocess
from tempfile import TemporaryDirectory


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


def ssh(node, script, seconds, args=()):
    (host, port), (username, key) = node
    trusted = Path.home() / ".ssh" / "known_hosts"
    with TemporaryDirectory(prefix="tilexr-ep16-ssh-") as temp:
        known = Path(temp) / "known_hosts"
        if trusted.is_file():
            shutil.copyfile(trusted, known)
        host_files = f'UserKnownHostsFile="{known.as_posix()}" "{(trusted.parent / "known_hosts2").as_posix()}"'
        remote = "bash -s -- " + shlex.join(args)
        command = [
            shutil.which("ssh"), "-T", "-i", str(key), "-o", "IdentitiesOnly=yes",
            "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new",
            "-o", host_files, "-o", "UpdateHostKeys=no", "-o", "ConnectTimeout=7",
            "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3",
            "-p", str(port), "-l", username, host, remote,
        ]
        try:
            result = subprocess.run(command, input=script.encode(), capture_output=True, timeout=seconds)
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


def prepare(nodes, settings, work, pool, report):
    inspected = list(pool.map(inspect, nodes))
    report["occupancy"] = [details for details, _ in inspected]
    idle = [
        index for index, (details, _) in enumerate(inspected)
        if details["exit"] == 0 and set(details["covered"]) >= set(range(8)) and not details["busy"]
    ]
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
        break
    else:
        return emit({**report, "status": "no_idle_reachable_pair"}, False)
    pair = (first, second)
    report["nodes"] = [index + 1 for index in pair]
    state = {"indices": pair, "bootstrap_ip": address, "revision": settings["revision"], "work": work}
    Path(settings["run_id"] + "-state.json").write_text(json.dumps(state), encoding="utf-8")
    script = Path(__file__).with_name("prepare-ep16.sh").read_text(encoding="utf-8")

    def build(index):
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

    results = list(pool.map(build, pair))
    ready = all(item["exit"] == 0 and item.get("prepared") == settings["revision"] for item in results)
    report.update(status="prepared" if ready else "prepare_failed", builds=results)
    return emit(report, ready)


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
        return prepare(nodes, settings, work, pool, {"revision": settings["revision"]})


if __name__ == "__main__":
    raise SystemExit(main())
