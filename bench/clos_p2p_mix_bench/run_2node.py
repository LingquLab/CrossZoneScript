#!/usr/bin/env python3
"""Local node launcher for clos_p2p_mix_bench (run one instance on node 0 and one on node 1)."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path
from typing import List


def main() -> int:
    ap = argparse.ArgumentParser(description="Launch clos_p2p_mix_bench workers on one node of a 2-node P2P pair.")
    ap.add_argument("--binary", required=True, type=Path, help="Path to clos_p2p_mix_bench binary")
    ap.add_argument("--elf", required=True, type=Path, help="Path to clos_p2p_mix_kernel.o")
    ap.add_argument("--cases", required=True, type=Path, help="Path to cases.tsv")
    ap.add_argument("--log-dir", required=True, type=Path, help="Directory for rank*.log")
    ap.add_argument("--node-index", required=True, type=int, choices=[0, 1], help="0 = sender node, 1 = receiver node")
    ap.add_argument("--comm-ip", required=True, help="Node 0 IPv4 for TILEXR_COMM_ID")
    ap.add_argument("--comm-port", type=int, default=29610, help="Bootstrap port for TILEXR_COMM_ID")
    ap.add_argument("--devices", default="0,1,2,3,4,5,6,7", help="Comma-separated NPU IDs on this node (e.g. '7' for 1v1 or '0,1,2,3,4,5,6,7' for 8v8)")
    ap.add_argument("--six", type=int, default=16)
    ap.add_argument("--two", type=int, default=8)
    ap.add_argument("--mem-cores", type=int, default=32)
    ap.add_argument("--batch", type=int, default=64)
    ap.add_argument("--sq-depth", type=int, default=0)
    ap.add_argument("--warmup", type=int, default=5)
    ap.add_argument("--samples", type=int, default=10)
    ap.add_argument("--clock-lead-ms", type=int, default=30)
    ap.add_argument("--split", default="contiguous", choices=["interleaved", "contiguous"])
    ap.add_argument("--verify", type=int, default=1, choices=[0, 1])
    ap.add_argument("--timeout", type=int, default=600)
    args = ap.parse_args()

    devices: List[int] = [int(x.strip()) for x in args.devices.split(",") if x.strip()]
    if not devices:
        print("No devices specified", file=sys.stderr)
        return 2
    per_node = len(devices)
    world = per_node * 2

    args.log_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    env["TILEXR_COMM_ID"] = f"{args.comm_ip}:{args.comm_port}"
    env["TILEXR_ENABLE_UDMA"] = "1"
    env["TILEXR_ENABLE_IPC"] = "1"
    env["TILEXR_UDMA_USE_PEER_MEM"] = "1"
    env["TILEXR_UDMA_SHARED_QP_COUNT"] = str(args.six + args.two)
    env["TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT"] = str(args.six)

    procs = []
    files = []
    try:
        for local_idx, dev in enumerate(devices):
            rank = args.node_index * per_node + local_idx
            cmd = [
                str(args.binary),
                "--rank", str(rank),
                "--world", str(world),
                "--device", str(dev),
                "--elf", str(args.elf),
                "--cases", str(args.cases),
                "--six", str(args.six),
                "--two", str(args.two),
                "--mem-cores", str(args.mem_cores),
                "--batch", str(args.batch),
                "--sq-depth", str(args.sq_depth),
                "--warmup", str(args.warmup),
                "--samples", str(args.samples),
                "--clock-lead-ms", str(args.clock_lead_ms),
                "--split", args.split,
                "--verify", str(args.verify),
            ]
            log_path = args.log_dir / f"rank{rank}.log"
            fh = log_path.open("w", encoding="utf-8")
            files.append(fh)
            p = subprocess.Popen(cmd, env=env, stdout=fh, stderr=subprocess.STDOUT)
            procs.append((rank, p, log_path))

        rc = 0
        for rank, p, log_path in procs:
            try:
                code = p.wait(timeout=args.timeout)
            except subprocess.TimeoutExpired:
                p.kill()
                code = 124
            if code != 0:
                print(f"rank {rank} exited with code {code} (see {log_path})", file=sys.stderr)
                rc = code if rc == 0 else rc
        return rc
    finally:
        for _, p, _ in procs:
            if p.poll() is None:
                p.kill()
        for fh in files:
            fh.close()


if __name__ == "__main__":
    raise SystemExit(main())
