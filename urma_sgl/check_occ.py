"""Quick read-only occupancy check on 8 hosts."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from ipaddress import IPv4Address
import json
import logging
from pathlib import Path

import selected_matrix as runner
from deploy import password


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    hosts = [str(IPv4Address(host)) for host in args["hosts"]]
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    secret = password()
    with ThreadPoolExecutor(max_workers=8) as pool:
        occ = list(pool.map(lambda host: runner.execute(host, secret, runner.occupancy, ""), hosts))
    out = [{"host": h, **row} for h, row in zip(hosts, occ)]
    print(json.dumps(out, separators=(",", ":")), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
