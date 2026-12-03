"""Summarize transfer windows from the saved EP16 split receiver traces."""
import argparse
import json
from pathlib import Path
import shlex

import benchmark


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--args-file", type=Path, required=True)
    parser.parse_args()
    analysis = Path(__file__).with_name("ep16_transfer_bandwidth_remote.py")
    command = shlex.join(["python3", "-", "/root/ubx-ep16-full-ca64da4"])
    output = benchmark.ssh("90.90.93.188", command, payload=analysis.read_bytes(),
                           timeout=110, stage="EP16 saved transfer traces")
    print(json.dumps(json.loads(output), separators=(",", ":")))


if __name__ == "__main__":
    main()
