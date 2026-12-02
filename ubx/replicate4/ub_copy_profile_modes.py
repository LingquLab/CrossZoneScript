"""Run the UB-copy revision with both profile modes on the .81/.86 EP32 pair."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

import benchmark
import profile_modes_benchmark

HOSTS = ("90.90.93.81", "90.90.93.86")
REVISION = "0efc056f17edb84aaa9975cc354e9bcf53dcec90"
TOOLKITS = ("/usr/local/Ascend/cann-9.3.0/set_env.sh",
            "/usr/local/Ascend/cann-9.2.T101/set_env.sh")
PROBE = """
import ipaddress
import json
from pathlib import Path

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
        if not address.is_unspecified and not address.is_link_local:
            usable.add((4 if address.ipv4_mapped else 6, int(attr.name)))
    common = usable if common is None else common & usable
print(json.dumps({'toolkits':toolkits,'gids':sorted(common or ())}))
"""


def main(args):
    with ThreadPoolExecutor(2) as pool:
        inventory = list(pool.map(lambda host: json.loads(benchmark.ssh(
            host, "python3 -", payload=PROBE.encode(), timeout=30, stage="benchmark prerequisites")), HOSTS))
    toolkit = next((version for version in TOOLKITS
                    if all(host["toolkits"][version] for host in inventory)), None)
    if toolkit is None:
        raise RuntimeError("No common CANN 9.3.0 or 9.2.T101 toolkit on the benchmark hosts")
    gids = [dict() for _ in HOSTS]
    for result, options in zip(inventory, gids):
        for family, index in result["gids"]:
            options.setdefault(family, index)
    family = next((ip for ip in (6, 4) if all(ip in options for options in gids)), None)
    if family is None:
        raise RuntimeError("No common RoCEv2 address family across the eight payload NICs on each host")
    settings = dict(args, hosts=HOSTS, revision=REVISION, toolkit=toolkit,
                    gid_indexes=dict(zip(HOSTS, (options[family] for options in gids))),
                    cleanup=False, ports=list(range(12000, 47000, 600)))
    destination = Path(settings["destination"])
    destination.mkdir(parents=True, exist_ok=True)
    (destination / "benchmark-environment.json").write_text(
        json.dumps({"hosts": HOSTS, "toolkit": toolkit, "gid_indexes": settings["gid_indexes"], "family": family}),
        encoding="utf-8")
    profile_modes_benchmark.main(settings)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    main(json.loads(parser.parse_args().args_file.read_text(encoding="utf-8")))
