"""Run the UB-copy revision with both profile modes on an available EP32 host pair."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from itertools import combinations
import json
from pathlib import Path
import tempfile
from subprocess import TimeoutExpired

import benchmark
import build
import profile_modes_benchmark

HOSTS = ("90.90.93.81", "90.90.93.86")
CANDIDATE_HOSTS = ("90.90.93.81", "90.90.93.188", "90.90.93.79")
CLEANUP_PAIR = ("90.90.93.81", "90.90.93.79")
REVISION = "0efc056f17edb84aaa9975cc354e9bcf53dcec90"
TOOLKITS = ("/usr/local/Ascend/cann-9.3.0/set_env.sh",
            "/usr/local/Ascend/cann-9.2.T101/set_env.sh")
PROBE = r"""
from concurrent.futures import ThreadPoolExecutor
import ipaddress
import json
from pathlib import Path
import re
import subprocess
import sys


def device_status(device):
    try:
        result = subprocess.run(["npu-smi", "info", "-t", "proc-mem", "-i", str(device)],
                                capture_output=True, text=True, timeout=10, errors="replace")
    except (OSError, subprocess.TimeoutExpired):
        return "unknown", "command_timeout_or_missing"
    if result.returncode:
        return "unknown", "command_failed"
    if not re.search(rf"NPU ID\s*:\s*{device}\b", result.stdout, re.I):
        return "unknown", "device_id_unavailable"
    if re.search(r"Process id\s*:\s*\d+", result.stdout, re.I):
        return "busy", None
    if "No process in device" in result.stdout:
        return "idle", None
    return "unknown", "unrecognized_output"


workers = int(sys.argv[1])
with ThreadPoolExecutor(workers) as pool:
    devices = list(pool.map(device_status, range(16)))
unresolved = [device for device, (state, _) in enumerate(devices) if state == "unknown"]
with ThreadPoolExecutor(min(2, workers)) as pool:
    for device, status in zip(unresolved, pool.map(device_status, unresolved)):
        devices[device] = status
occupancy = {state: sum(item[0] == state for item in devices) for state in ("idle", "busy", "unknown")}
unknown = {index: reason for index, (_, reason) in enumerate(devices) if reason is not None}
toolkits = {candidate: Path(candidate).is_file() for candidate in (
    '/usr/local/Ascend/cann-9.3.0/set_env.sh', '/usr/local/Ascend/cann-9.2.T101/set_env.sh',
)}
common = None
for nic in range(8):
    port = Path(f'/sys/class/infiniband/hrn5_{nic}/ports/1')
    usable = set()
    for attr in (port/'gid_attrs/types').glob('*'):
        if not attr.name.isdecimal():
            continue
        try:
            if attr.read_text().strip() != 'RoCE v2':
                continue
            address = ipaddress.IPv6Address((port/'gids'/attr.name).read_text().strip())
        except (OSError, ValueError):
            # Drivers can enumerate empty GID slots that return EINVAL on read.
            continue
        if address.is_unspecified:
            continue
        if address.is_link_local:
            family = "link-local"
        else:
            family = "ipv4" if address.ipv4_mapped else "ipv6"
        usable.add((family, int(attr.name)))
    common = usable if common is None else common & usable
print(json.dumps({'toolkits':toolkits,'gids':sorted(common or ()),'occupancy':occupancy,'unknown_devices':unknown}))
"""


def inventory(host):
    workers = 1 if host == CLEANUP_PAIR[0] else 4
    try:
        return json.loads(benchmark.ssh(
            host, f"python3 - {workers}", payload=PROBE.encode(), timeout=345, stage="benchmark prerequisites"))
    except (RuntimeError, ValueError, TimeoutExpired):
        return dict(occupancy=dict(idle=0, busy=0, unknown=16), error="prerequisites_probe_failed")


def select_pair(inventories, cleanup_host=None):
    available = [host for host, item in inventories.items()
                 if item["occupancy"]["idle"] == 16 or (
                     host == cleanup_host and item["occupancy"]["idle"] + item["occupancy"]["busy"] == 16)]
    for hosts in combinations(available, 2):
        toolkit = next((version for version in TOOLKITS
                        if all(inventories[host]["toolkits"][version] for host in hosts)), None)
        if toolkit is None:
            continue
        families = ("ipv6", "ipv4")
        if hosts == CLEANUP_PAIR and cleanup_host == CLEANUP_PAIR[1]:
            families += ("link-local",)
        for family in families:
            gid_indexes = {
                host: next((index for ip, index in inventories[host]["gids"] if ip == family), None)
                for host in hosts
            }
            if None not in gid_indexes.values():
                return hosts, toolkit, gid_indexes, family
    return None


def clear_target_occupants():
    remote = (Path(__file__).with_name("run_remote.py")).read_text(encoding="utf-8")
    helpers = remote.partition("def preflight(")[0]
    cleanup = """
from tempfile import TemporaryDirectory
with TemporaryDirectory(prefix="ubx-npu-cleanup-", dir="/root") as folder:
    ROOT = Path(folder)
    initial = occupants()
    report = clear_occupants(initial)
    remaining = occupants()
print(json.dumps(dict(initial=len(initial), remaining=len(remaining), **report)))
"""
    return json.loads(benchmark.ssh(CLEANUP_PAIR[1], "python3 -",
        payload=(helpers + cleanup).encode(), timeout=100, stage="clear target NPU occupants"))


def run(args, candidates, cleanup_host=None):
    with ThreadPoolExecutor(len(candidates)) as pool:
        inventories = dict(zip(candidates, pool.map(inventory, candidates)))
    occupancy = {host: {**item["occupancy"], **{key: item[key] for key in ("error", "unknown_devices")
                 if item.get(key)}} for host, item in inventories.items()}
    selection = select_pair(inventories, cleanup_host)
    environment = {"occupancy": occupancy}
    if selection is not None:
        hosts, toolkit, gid_indexes, family = selection
        environment.update(hosts=hosts, toolkit=toolkit, gid_indexes=gid_indexes, family=family)
    destination = Path(args["destination"])
    assert destination.is_absolute()
    destination.mkdir(parents=True, exist_ok=True)
    environment_file = destination / "benchmark-environment.json"
    environment_file.write_text(json.dumps(environment), encoding="utf-8")
    if selection is None:
        print(json.dumps(dict(status="no_compatible_idle_pair", **environment), separators=(",", ":")))
        return
    if cleanup_host is not None:
        cleanup = clear_target_occupants()
        environment["cleanup"] = {cleanup_host: cleanup}
        environment_file.write_text(json.dumps(environment), encoding="utf-8")
        if cleanup["remaining"]:
            print(json.dumps(dict(status="npu_cleanup_incomplete", **environment), separators=(",", ":")))
            return
    settings = dict(args, hosts=hosts, revision=REVISION, toolkit=toolkit, gid_indexes=gid_indexes,
                    cleanup=False, ports=list(range(12000, 47000, 600)))
    if args.get("auto_select") or cleanup_host is not None:
        suffix = "-".join(host.rsplit(".", 1)[-1] for host in hosts)
        settings["build_tag"] = args["build_tag"] + "-" + suffix
        settings["run_suffix"] = args["run_suffix"] + "-" + suffix
    result = profile_modes_benchmark.main(settings, emit=False)
    print(json.dumps(dict(status="complete", **result, occupancy=occupancy,
                          cleanup=environment.get("cleanup")), separators=(",", ":")))


def main(args):
    cleanup_pair = args.get("clear_79_occupants", False)
    if not args.get("auto_select") and not cleanup_pair:
        run(args, HOSTS)
        return
    with tempfile.TemporaryDirectory(prefix="ubx-ep32-ssh-") as folder:
        known_hosts = Path(folder) / "known_hosts"
        prior = [Path.home() / ".ssh" / name for name in ("known_hosts", "known_hosts2")]
        known_hosts.write_bytes(b"\n".join(path.read_bytes() for path in prior if path.is_file()))
        host = "90.90.93.79"
        build.SSH_HOST_OPTIONS[host] = [
            "-o", "StrictHostKeyChecking=accept-new", "-o", "UpdateHostKeys=no",
            "-o", f'UserKnownHostsFile="{known_hosts.as_posix()}"',
        ]
        try:
            if cleanup_pair:
                run(args, CLEANUP_PAIR, cleanup_host=CLEANUP_PAIR[1])
            else:
                run(args, CANDIDATE_HOSTS)
        finally:
            build.SSH_HOST_OPTIONS.pop(host)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    main(json.loads(parser.parse_args().args_file.read_text(encoding="utf-8")))
