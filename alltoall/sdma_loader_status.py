"""Read the actual per-rank status dump from an LR8 SST loader control."""

import json
from pathlib import Path
import struct
import sys


def read(path):
    return json.loads(path.read_text()) if path.is_file() else {}


def main():
    suite = Path('/work/8p-suite')
    scenario = read(suite / 'scenario.json')
    execution = read(suite / 'execution.json')
    runs = sorted((suite / 'runs').glob('*/run.json'))
    result = read(runs[0]) if len(runs) == 1 else {}
    report = {"runner": execution.get("runner_returncode"), "sst_exit": result.get("returncode"),
              "state": execution.get("state"), "sim_us": execution.get("simulated_us"),
              "failure": result.get("error", "")[:128], "log": str(runs[0].with_name('sim.log')) if runs else None}
    if not scenario:
        print(json.dumps(report))
        return
    sys.path.insert(0, str(suite))
    from case_tools import extract_ranges

    enabled, workspaces, prewarm = [], [], []
    status = []
    for record in scenario["ranks"]:
        rank = record["rank"]
        comm = (suite / f"input_bin/rank{rank}/comm_args.bin").read_bytes()
        enabled.append(bool(struct.unpack_from("<I", comm, 16)[0] & (1 << 11)))
        workspaces.append(struct.unpack_from("<Q", comm, 529864)[0] != 0)
        address = record["status_addr"] - record["sys_va_base_addr"]
        for die in (1, 2):
            path = suite / 'bin' / f'david_{rank}_die{die}_kernelStatus.bin'
            if not path.is_file():
                continue
            try:
                payload = extract_ranges([path], {"status": (address, 40)})["status"]
            except ValueError:
                continue
            words = struct.unpack("<5Q", payload)
            if any(words):
                status.append([rank, die, *words])
            if words == (7, 32, 0, rank, 0):
                prewarm.append(rank)
    report.update(enabled=sum(enabled), nonnull_workspace=sum(workspaces), rank_count=len(enabled),
                  prewarm_error_ranks=sorted(set(prewarm)), first_nonzero=status[:1],
                  aggregate_validation=result.get('validation', {}).get('status'))
    (suite / 'sdma-loader-status.json').write_text(json.dumps({**report, "nonzero_status": status}, indent=2))
    print(json.dumps(report, separators=(",", ":")))


if __name__ == "__main__":
    main()
