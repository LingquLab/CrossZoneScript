#!/usr/bin/env python3
"""Launch one node's local ranks for clos_scale_mix_bench (N nodes x L cards)."""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser()
    p.add_argument("--binary", required=True)
    p.add_argument("--elf", required=True)
    p.add_argument("--cases", required=True)
    p.add_argument("--log-dir", required=True)
    p.add_argument("--node-index", type=int, required=True)
    p.add_argument("--num-nodes", type=int, default=8)
    p.add_argument("--comm-ip", required=True)
    p.add_argument("--comm-port", type=int, default=29800)
    p.add_argument("--devices", default="0,1,2,3,4,5,6,7")
    p.add_argument("--six", type=int, default=16)
    p.add_argument("--two", type=int, default=8)
    p.add_argument("--mem-cores", type=int, default=32)
    p.add_argument("--batch", type=int, default=64)
    p.add_argument("--warmup", type=int, default=5)
    p.add_argument("--samples", type=int, default=10)
    p.add_argument("--clock-lead-ms", type=int, default=40)
    p.add_argument("--verify", type=int, default=1)
    p.add_argument("--timeout", type=int, default=900)
    return p.parse_args()


def main() -> int:
    args = parse_args()
    devices = [int(x) for x in args.devices.split(",") if x.strip() != ""]
    local_size = len(devices)
    world = local_size * args.num_nodes
    log_dir = Path(args.log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)

    env_base = os.environ.copy()
    env_base["TILEXR_COMM_IP"] = args.comm_ip
    env_base["TILEXR_COMM_PORT"] = str(args.comm_port)
    env_base.setdefault("HCCL_IF_IP", args.comm_ip)

    procs: list[tuple[int, subprocess.Popen, object]] = []
    for local_idx, dev in enumerate(devices):
        rank = args.node_index * local_size + local_idx
        cmd = [
            args.binary,
            "--rank", str(rank),
            "--world", str(world),
            "--device", str(dev),
            "--elf", args.elf,
            "--cases", args.cases,
            "--six", str(args.six),
            "--two", str(args.two),
            "--mem-cores", str(args.mem_cores),
            "--batch", str(args.batch),
            "--warmup", str(args.warmup),
            "--samples", str(args.samples),
            "--clock-lead-ms", str(args.clock_lead_ms),
            "--verify", str(args.verify),
        ]
        log_path = log_dir / f"rank{rank}.log"
        f = open(log_path, "w", encoding="utf-8")
        p = subprocess.Popen(cmd, stdout=f, stderr=subprocess.STDOUT, env=env_base)
        procs.append((rank, p, f))

    deadline = time.monotonic() + args.timeout
    failed: list[tuple[int, int]] = []
    try:
        while True:
            alive = 0
            for rank, p, _ in procs:
                rc = p.poll()
                if rc is None:
                    alive += 1
            if alive == 0:
                break
            if time.monotonic() > deadline:
                for _, p, _ in procs:
                    if p.poll() is None:
                        p.kill()
                print(f"TIMEOUT node={args.node_index}", file=sys.stderr)
                return 124
            time.sleep(0.25)
    finally:
        for rank, p, f in procs:
            rc = p.wait()
            f.close()
            if rc != 0:
                failed.append((rank, rc))

    if failed:
        print(f"FAILED node={args.node_index} ranks={failed}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
