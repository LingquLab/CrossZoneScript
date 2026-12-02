"""Measure the single-landing AB Dispatch commit on a fixed EP32 pair."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile

import build
import profile_modes_benchmark
from ub_copy_profile_modes import TOOLKITS, inventory

HOSTS = ("90.90.93.188", "90.90.93.79")
REVISION = "bc995a149e159ef3f3380cb9a1fe8c83c5224e0d"
BATCH_SIZES = (32, 64, 128)


def run(args):
    with ThreadPoolExecutor(2) as pool:
        inventories = dict(zip(HOSTS, pool.map(inventory, HOSTS)))
    destination = Path(args["destination"])
    assert destination.is_absolute()
    destination.mkdir(parents=True, exist_ok=True)
    environment = destination / "benchmark-environment.json"
    environment.write_text(json.dumps({"hosts": HOSTS, "inventory": inventories}), encoding="utf-8")

    unavailable = {host: info["occupancy"] for host, info in inventories.items()
                   if info["occupancy"]["unknown"]}
    if unavailable:
        print(json.dumps(dict(status="device_occupancy_unknown", hosts=unavailable)))
        return

    toolkit = next((path for path in TOOLKITS if all(info["toolkits"][path] for info in inventories.values())), None)
    for family in ("ipv4", "ipv6", "link-local"):
        indexes = {host: next((index for kind, index in info["gids"] if kind == family), None)
                   for host, info in inventories.items()}
        if None not in indexes.values():
            break
    if not toolkit or None in indexes.values():
        print(json.dumps(dict(status="no_common_runtime_or_roce_gid", hosts=HOSTS,
                              toolkits=[info["toolkits"] for info in inventories.values()],
                              gids=[info["gids"] for info in inventories.values()])))
        return
    environment.write_text(json.dumps(dict(hosts=HOSTS, inventory=inventories, toolkit=toolkit,
                                          gid_indexes=indexes, family=family)), encoding="utf-8")

    batches = args.get("batch_sizes", BATCH_SIZES)
    assert batches and set(batches) <= set(BATCH_SIZES)
    settings = dict(args, destination=str(destination), revision=REVISION, hosts=HOSTS,
                    toolkit=toolkit, gid_indexes=indexes, cleanup=False, batch_sizes=batches,
                    modes_by_batch={str(bs): ["core-total"] for bs in batches},
                    ports=list(range(12000, 47000, 700)))
    result = profile_modes_benchmark.main(settings, emit=False)
    print(json.dumps(dict(result, toolkit=Path(toolkit).parent.name, gid_indexes=indexes), separators=(",", ":")))


def main(args):
    with tempfile.TemporaryDirectory(prefix="ubx-ep32-ssh-") as folder:
        known = Path(folder) / "known_hosts"
        prior = [Path.home() / ".ssh" / name for name in ("known_hosts", "known_hosts2")]
        known.write_bytes(b"\n".join(path.read_bytes() for path in prior if path.is_file()))
        build.SSH_HOST_OPTIONS[HOSTS[1]] = [
            "-o", "StrictHostKeyChecking=accept-new", "-o", "UpdateHostKeys=no",
            "-o", f'UserKnownHostsFile="{known.as_posix()}"',
        ]
        try:
            run(args)
        finally:
            build.SSH_HOST_OPTIONS.pop(HOSTS[1])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    main(json.loads(parser.parse_args().args_file.read_text(encoding="utf-8")))
