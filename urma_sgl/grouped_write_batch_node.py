"""在单节点单次拉起 8 rank，批处理执行多档 hidden 的 WRITE 单 SGE 对比矩阵。"""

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


def split_case_logs(rank0_log):
    blocks = {}
    current = None
    for line in rank0_log.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("URMA_CASE_BEGIN "):
            current = line.removeprefix("URMA_CASE_BEGIN ").strip()
            blocks[current] = []
        elif current is not None:
            blocks[current].append(line)
            if line.startswith(f"URMA_CASE_PASS key={current} "):
                current = None
    return blocks


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--node-index", type=int, required=True)
    parser.add_argument("--comm-ip", required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--hiddens", required=True, help="逗号分隔的 hidden 列表，如 10240,2048")
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--clock-lead-ms", type=int, default=30)
    parser.add_argument("--six-port-qps", type=int, choices=(16, 48), default=48)
    parser.add_argument("--two-port-qps", type=int, choices=(0, 16), default=16)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    assert WARMUP == SAMPLES and WARMUP in (5, 10)
    hiddens = [int(x) for x in args.hiddens.split(",") if x]
    assert hiddens
    binary = (args.build / "urma_bench").resolve()
    elf = (args.build / "urma_coalesce_kernel.o").resolve()
    ranks = list(range(args.node_index * RANKS_PER_NODE, (args.node_index + 1) * RANKS_PER_NODE))
    hiddens_csv = ",".join(str(h) for h in hiddens)
    packs_csv = ",".join(str(p) for p in PACKS)
    bs_csv = ",".join(str(b) for b in BS_VALUES)
    modes_csv = ",".join(MODES)

    commands = [
        [str(binary), str(rank), str(WORLD), str(device), str(max(BS_VALUES)), str(PACKS[0]), "16",
         "write", "single", "clos_fullmesh", "expert_peer", "direct", str(args.six_port_qps),
         str(args.two_port_qps), "0", str(elf),
         "--batch-matrix", hiddens_csv, packs_csv, bs_csv, modes_csv]
        for device, rank in enumerate(ranks)
    ]
    if args.dry_run:
        print(json.dumps({"hiddens": hiddens, "cases": len(hiddens) * len(PACKS) * len(BS_VALUES) * len(MODES),
                          "commands": commands}))
        return

    env = {
        **os.environ,
        "TILEXR_COMM_ID": f"{args.comm_ip}:{args.port}",
        "TILEXR_ENABLE_UDMA": "1",
        "TILEXR_UDMA_USE_PEER_MEM": "0",
        "TILEXR_UDMA_SHARED_QP_COUNT": str(args.six_port_qps + args.two_port_qps),
        "TILEXR_UDMA_SHARED_QP_SIX_PORT_COUNT": str(args.six_port_qps),
        "TILEXR_CLOCK_LEAD_MS": str(args.clock_lead_ms),
    }
    batch_dir = args.output / "batch-logs"
    batch_dir.mkdir(parents=True, exist_ok=True)
    codes = launch(commands, ranks, env, batch_dir, args.timeout)
    expected_cases = len(hiddens) * len(PACKS) * len(BS_VALUES) * len(MODES)
    rank_texts = {rank: (batch_dir / f"rank{rank}.log").read_text(encoding="utf-8", errors="replace") for rank in ranks}
    all_batch_ok = all(
        code == 0 and f"PASS_BATCH rank={rank} cases={expected_cases} warmup={WARMUP} samples={SAMPLES}" in rank_texts[rank]
        for rank, code in zip(ranks, codes)
    )
    rank0_blocks = split_case_logs(batch_dir / "rank0.log") if args.node_index == 0 else {}

    rows = {str(h): {} for h in hiddens}
    for hidden, pack, bs, mode in product(hiddens, PACKS, BS_VALUES, MODES):
        grouped = mode == "group32p"
        case = Case("clos_fullmesh", bs, "write", "single", pack, 16, args.six_port_qps, args.two_port_qps,
                    "expert_peer", "direct", 0)
        fields = {**asdict(case), "routing": "uniform", "rank_group_size": 32 if grouped else 64,
                  "hidden": hidden, "aiv_cores": 16, "doorbell_unit": "token",
                  "write_dtype": "fp8_scale" if env.get("TILEXR_WRITE_FP8_SCALE") == "1" else "bf16"}
        case_key = f"h{hidden}-{bs}-write-{pack}-{mode}"
        short_key = f"{bs}-write-{pack}-{mode}"
        directory = args.output / f"write-hidden-{hidden}" / f"{case.name}-{mode}-h{hidden}"
        directory.mkdir(parents=True, exist_ok=True)
        status = {"name": directory.name, "node": args.node_index, "exit": codes}
        try:
            if not all(
                f"URMA_CASE_PASS key={case_key} rank={rank} warmup={WARMUP} samples={SAMPLES}" in rank_texts[rank]
                for rank in ranks
            ):
                raise ValueError("rank 用例未通过")
            rows[str(hidden)][short_key] = True
            if args.node_index == 0:
                lines = rank0_blocks.get(case_key)
                if not lines:
                    raise ValueError("缺少 rank0 用例输出")
                case_log = directory / "rank0.log"
                case_log.write_text("\n".join(lines) + "\n", encoding="utf-8")
                result = read_result(case_log, WORLD, case)
                result["case"] = fields
                assert result["alignment"] == "sleep_at_same_stream"
                write_json(directory / "result.json", result)
                bandwidth = result["bandwidth_gb_s_per_rank"]
                rows[str(hidden)][short_key] = {plane: bandwidth[plane]["mean"] for plane in ("clos", "total")}
            status["passed"] = True
        except (OSError, ValueError, AssertionError) as error:
            status.update(passed=False, error=str(error))
            rows[str(hidden)][short_key] = False
        write_json(directory / f"node{args.node_index}.json", status)

    print(json.dumps({"batch_ok": all_batch_ok, "rows": rows}, separators=(",", ":")))


if __name__ == "__main__":
    main()
