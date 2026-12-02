"""Measure the single-landing AB Dispatch commit on a fixed EP32 pair."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shlex
import tempfile

import benchmark
import build
import profile_modes_benchmark
from ub_copy_profile_modes import TOOLKITS, inventory

HOSTS = ("90.90.93.188", "90.90.93.79")
REPLACEMENT_HOSTS = ("90.90.93.81", "90.90.93.188")
REVISION = "bc995a149e159ef3f3380cb9a1fe8c83c5224e0d"
BATCH_SIZES = (32, 64, 128)
REMOTE_CLEANUP = r'''
root = os.fsencode(sys.argv[1])

def workload(pid):
    proc = Path('/proc') / str(pid)
    try:
        identity = start_time(pid)
        command = (proc / 'cmdline').read_bytes()
        executable = os.fsencode(os.readlink(proc / 'exe'))
    except OSError:
        return None
    if not command or root in command or executable.startswith(root + b'/'):
        return None
    return identity if start_time(pid) == identity else None

before = occupants()
original = {pid: workload(pid) for pid in before if pid > 1 and pid not in (os.getpid(), os.getppid())}
report = {'before': len(before), 'term_sent': 0, 'kill_sent': 0}
for sig, field in ((signal.SIGTERM, 'term_sent'), (signal.SIGKILL, 'kill_sent')):
    for pid in occupants() & original.keys():
        if original[pid] is None or workload(pid) != original[pid]:
            continue
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            continue
        report[field] += 1
    if report[field]:
        time.sleep(4)
report['remaining_original'] = sum(
    original[pid] is not None and workload(pid) == original[pid] for pid in occupants() & original.keys()
)
print(json.dumps(report))
'''


def release_occupancy(args):
    assert args['build_tag'] == 'ab-188-79'
    root = '/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79'
    helpers = Path(__file__).with_name('run_remote.py').read_text().split('def clear_occupants(', 1)[0]
    command = shlex.join(['python3', '-', root])

    def release(host):
        result = benchmark.ssh(host, command, payload=(helpers + REMOTE_CLEANUP).encode(),
                               timeout=115, stage='release NPU occupancy')
        return dict(host=host, **json.loads(result))

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(release, HOSTS))
    print(json.dumps({'hosts': results}, separators=(',', ':')))


def run(args, hosts):
    with ThreadPoolExecutor(2) as pool:
        inventories = dict(zip(hosts, pool.map(inventory, hosts)))
    destination = Path(args["destination"])
    assert destination.is_absolute()
    destination.mkdir(parents=True, exist_ok=True)
    environment = destination / "benchmark-environment.json"
    environment.write_text(json.dumps({"hosts": hosts, "inventory": inventories}), encoding="utf-8")

    unavailable = {host: info["occupancy"] for host, info in inventories.items()
                   if info["occupancy"]["unknown"]}
    if unavailable:
        print(json.dumps(dict(status="device_occupancy_unknown", hosts=unavailable)))
        return

    common_toolkit = next((path for path in TOOLKITS
                           if all(info["toolkits"][path] for info in inventories.values())), None)
    toolkits = {host: common_toolkit or next((path for path in TOOLKITS if info["toolkits"][path]), None)
                for host, info in inventories.items()}
    for family in ("ipv4", "ipv6", "link-local"):
        indexes = {host: next((index for kind, index in info["gids"] if kind == family), None)
                   for host, info in inventories.items()}
        if None not in indexes.values():
            break
    if None in toolkits.values() or None in indexes.values():
        print(json.dumps(dict(status="runtime_or_common_roce_gid_unavailable", hosts=hosts,
                              toolkits=[info["toolkits"] for info in inventories.values()],
                              gids=[info["gids"] for info in inventories.values()])))
        return
    environment.write_text(json.dumps(dict(hosts=hosts, inventory=inventories, toolkit_by_host=toolkits,
                                          gid_indexes=indexes, family=family)), encoding="utf-8")

    batches = args.get("batch_sizes", BATCH_SIZES)
    assert batches and set(batches) <= set(BATCH_SIZES)
    settings = dict(args, destination=str(destination), revision=REVISION, hosts=hosts,
                    toolkit_by_host=toolkits, gid_indexes=indexes, cleanup=args.get('cleanup', False), batch_sizes=batches,
                    modes_by_batch={str(bs): ["core-total"] for bs in batches},
                    ports=list(range(12000, 47000, 700)))
    result = profile_modes_benchmark.main(settings, emit=False)
    toolkit_versions = {host: Path(path).parent.name for host, path in toolkits.items()}
    print(json.dumps(dict(result, toolkit_by_host=toolkit_versions, gid_indexes=indexes), separators=(",", ":")))


def main(args):
    hosts = tuple(args.get("hosts", HOSTS))
    assert hosts in (HOSTS, REPLACEMENT_HOSTS)
    if hosts == REPLACEMENT_HOSTS:
        assert not args.get('cleanup_only', False)
        run(args, hosts)
        return
    with tempfile.TemporaryDirectory(prefix="ubx-ep32-ssh-") as folder:
        known = Path(folder) / "known_hosts"
        prior = [Path.home() / ".ssh" / name for name in ("known_hosts", "known_hosts2")]
        known.write_bytes(b"\n".join(path.read_bytes() for path in prior if path.is_file()))
        build.SSH_HOST_OPTIONS[HOSTS[1]] = [
            "-o", "StrictHostKeyChecking=accept-new", "-o", "UpdateHostKeys=no",
            "-o", f'UserKnownHostsFile="{known.as_posix()}"',
        ]
        try:
            if args.get('cleanup_only', False):
                release_occupancy(args)
            else:
                run(args, hosts)
        finally:
            build.SSH_HOST_OPTIONS.pop(HOSTS[1])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    main(json.loads(parser.parse_args().args_file.read_text(encoding="utf-8")))
