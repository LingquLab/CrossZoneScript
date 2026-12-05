"""在单节点执行一档 hidden 的 WRITE 单 SGE 对比。"""

import argparse
from dataclasses import asdict
from itertools import product
import json
import os
from pathlib import Path

from run import Case, RANKS_PER_NODE, SAMPLES, WARMUP, launch, read_result, write_json


BS_VALUES = (64, 128, 256, 512)
PACKS = (1, 2, 3, 4)
MODES = ("group32p", "flat64p")
WORLD = 64


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--node-index", type=int, required=True)
    parser.add_argument("--comm-ip", required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--hidden", type=int, required=True)
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    assert WARMUP == SAMPLES and WARMUP in (5, 10)
    binary = (args.build / "urma_bench").resolve()
    elf = (args.build / "urma_coalesce_kernel.o").resolve()
    ranks = range(args.node_index * RANKS_PER_NODE, (args.node_index + 1) * RANKS_PER_NODE)
    env = {**os.environ, "TILEXR_ENABLE_UDMA": "1", "TILEXR_UDMA_USE_PEER_MEM": "0",
           "TILEXR_UDMA_SHARED_QP_COUNT": "64", "TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT": "48"}
    results = {}
    for index, (pack, bs, mode) in enumerate(product(PACKS, BS_VALUES, MODES)):
        grouped = mode == "group32p"
        case = Case("clos_fullmesh", bs, "write", "single", pack, 16, 48, 16, "expert_peer", "direct", 0)
        fields = {**asdict(case), "routing": "uniform", "rank_group_size": 32 if grouped else 64,
                  "hidden": args.hidden, "aiv_cores": 16, "doorbell_unit": "token"}
        commands = [
            [str(binary), str(rank), str(WORLD), str(device), str(bs), str(pack), "16", "write", "single",
             case.scenario, case.scope, case.layout, "48", "16", "0", str(elf),
             "--grouped-32p" if grouped else "--flat-64p", str(args.hidden)]
            for device, rank in enumerate(ranks)
        ]
        if args.dry_run:
            print(json.dumps({"case": fields, "commands": commands}))
            continue
        directory = args.output / f"{case.name}-{mode}-h{args.hidden}"
        directory.mkdir()
        key = f"{bs}-write-{pack}-{mode}"
        status = {"name": directory.name, "node": args.node_index}
        try:
            endpoint = f"{args.comm_ip}:{args.port + 4 * index}"
            codes = launch(commands, ranks, {**env, "TILEXR_COMM_ID": endpoint}, directory, args.timeout)
            status["exit"] = codes
            if any(code != 0 or f"PASS rank={rank} warmup={WARMUP} samples={SAMPLES}" not in
                   (directory / f"rank{rank}.log").read_text(errors="replace")
                   for rank, code in zip(ranks, codes)):
                raise ValueError("rank 检查失败")
            results[key] = True
            if args.node_index == 0:
                result = read_result(directory / "rank0.log", WORLD, case)
                result["case"] = fields
                assert result["alignment"] == "sleep_at_same_stream"
                write_json(directory / "result.json", result)
                bandwidth = result["bandwidth_gb_s_per_rank"]
                results[key] = {plane: bandwidth[plane]["mean"] for plane in ("clos", "total")}
            status["passed"] = True
        except (OSError, ValueError, AssertionError) as error:
            status.update(passed=False, error=str(error))
            results[key] = False
        write_json(directory / f"node{args.node_index}.json", status)
    if not args.dry_run:
        print(json.dumps({"rows": results}, separators=(",", ":")))


if __name__ == "__main__":
    main()
