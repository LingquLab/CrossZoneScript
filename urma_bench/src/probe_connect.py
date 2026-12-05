#!/usr/bin/env python3
"""Multi-plane URMA benchmark connection probe (Hcomm multi-endpoint).

Supports:
- n groups of 16 six-port CLOS jetties (--six-groups N, default 1 -> 16, 3 -> 48)
- optional 2-port CLOS jetties (--two-groups 0|1 or --with-two-port)
- optional intra-node single-port FullMesh (--fullmesh / --no-fullmesh)
- write-only payload arena sizing for BF16 and FP8+scale (--dtype bf16|fp8_scale)
- single-node spawn (--world 8) or multi-node torchrun (RANK / WORLD_SIZE / LOCAL_RANK)
"""

import argparse
import ctypes as C
from datetime import timedelta
import json
import os
from pathlib import Path
import socket
import sys

JSON_BUF_LEN = 128 * 1024


class UrmaBenchConnectCArgs(C.Structure):
    _fields_ = [
        ("group_name", C.c_char_p),
        ("root_info_path", C.c_char_p),
        ("topo_file_path", C.c_char_p),
        ("buffer_tag", C.c_char_p),
        ("rank_hosts", C.POINTER(C.c_uint32)),
        ("rank_hosts_len", C.c_uint32),
        ("rank_idx", C.c_uint32),
        ("num_ranks", C.c_uint32),
        ("cores", C.c_uint32),
        ("six_port_groups", C.c_uint32),
        ("two_port_groups", C.c_uint32),
        ("enable_fullmesh", C.c_uint32),
        ("dtype", C.c_uint32),
        ("hidden", C.c_uint32),
        ("bs", C.c_uint32),
        ("experts_per_rank", C.c_uint32),
        ("connect_timeout_sec", C.c_uint32),
        ("stream", C.c_uint64),
    ]


def build_rank_hosts(world: int, ranks_per_host: int, single_node_clos: bool) -> list[int]:
    if single_node_clos or world <= ranks_per_host:
        return []
    if world % ranks_per_host != 0:
        raise ValueError(f"world={world} must be divisible by ranks_per_host={ranks_per_host}")
    return [rank // ranks_per_host for rank in range(world)]


def run_rank(rank: int, world: int, local_rank: int, args: argparse.Namespace) -> None:
    import torch
    import torch.distributed as dist
    import torch_npu  # noqa: F401

    torch.set_num_threads(1)
    torch.npu.set_device(local_rank)
    dist.init_process_group("hccl", rank=rank, world_size=world, timeout=timedelta(seconds=args.timeout))
    try:
        # Warm up HCCL communicator so the rank graph is initialized.
        check = torch.tensor([rank], device=f"npu:{local_rank}", dtype=torch.int32)
        dist.all_reduce(check)
        expected_sum = world * (world - 1) // 2
        if int(check.item()) != expected_sum:
            raise RuntimeError(f"rank={rank} HCCL warmup mismatch: got {check.item()}, expected {expected_sum}")

        group = dist.group.WORLD
        comm_name = group._get_backend(torch.device("npu")).get_hccl_comm_name(rank).encode("utf-8")

        lib = C.CDLL(str(args.lib.resolve(strict=True)))
        lib.ds_urma_bench_inspect_links.argtypes = [
            C.c_char_p, C.c_uint32, C.c_uint32, C.c_char_p, C.c_char_p, C.c_uint32
        ]
        lib.ds_urma_bench_inspect_links.restype = C.c_int

        lib.ds_urma_bench_connect_probe.argtypes = [
            C.POINTER(UrmaBenchConnectCArgs), C.c_char_p, C.c_uint32
        ]
        lib.ds_urma_bench_connect_probe.restype = C.c_int

        buf = C.create_string_buffer(JSON_BUF_LEN)
        root_info_bytes = args.root_info_path.encode("utf-8") if args.root_info_path else None
        rc = lib.ds_urma_bench_inspect_links(comm_name, rank, world, root_info_bytes, buf, JSON_BUF_LEN)
        inspect_res = json.loads(buf.value.decode("utf-8"))
        if rank == 0 or rc != 0 or args.verbose:
            print(json.dumps({"stage": "inspect_links", **inspect_res}, ensure_ascii=False), flush=True)
        if rc != 0 or not inspect_res.get("ok"):
            raise RuntimeError(f"rank={rank} inspect_links failed: {inspect_res}")

        if args.mode == "inspect":
            dist.barrier()
            return

        rank_hosts = build_rank_hosts(world, args.ranks_per_host, args.single_node_clos)
        hosts_arr = (C.c_uint32 * len(rank_hosts))(*rank_hosts) if rank_hosts else None
        stream_ptr = int(torch.npu.current_stream(local_rank).npu_stream)
        c_args = UrmaBenchConnectCArgs(
            group_name=comm_name,
            root_info_path=root_info_bytes,
            topo_file_path=args.topo_file_path.encode("utf-8") if args.topo_file_path else None,
            buffer_tag=args.buffer_tag.encode("utf-8"),
            rank_hosts=hosts_arr,
            rank_hosts_len=len(rank_hosts),
            rank_idx=rank,
            num_ranks=world,
            cores=args.cores,
            six_port_groups=args.six_groups,
            two_port_groups=args.two_groups,
            enable_fullmesh=1 if (args.fullmesh and len(rank_hosts) > 0) else 0,
            dtype=1 if args.dtype == "fp8_scale" else 0,
            hidden=args.hidden,
            bs=args.bs,
            experts_per_rank=args.experts_per_rank,
            connect_timeout_sec=args.timeout,
            stream=stream_ptr,
        )

        buf = C.create_string_buffer(JSON_BUF_LEN)
        rc = lib.ds_urma_bench_connect_probe(C.byref(c_args), buf, JSON_BUF_LEN)
        connect_res = json.loads(buf.value.decode("utf-8"))
        if rank == 0 or rc != 0 or args.verbose:
            print(json.dumps({"stage": "connect_probe", **connect_res}, ensure_ascii=False), flush=True)
        if rc != 0 or not connect_res.get("ok"):
            raise RuntimeError(f"rank={rank} connect_probe failed: {connect_res}")

        dist.barrier()
        if rank == 0:
            print(
                json.dumps(
                    {
                        "stage": "summary",
                        "ok": True,
                        "world": world,
                        "cores": args.cores,
                        "six_port_jetties": args.six_groups * args.cores,
                        "two_port_jetties": args.two_groups * args.cores,
                        "fullmesh": bool(args.fullmesh and len(rank_hosts) > 0),
                        "dtype": args.dtype,
                        "hidden": args.hidden,
                        "row_bytes": connect_res["row_bytes"],
                        "arena_bytes": connect_res["arena_bytes"],
                    },
                    ensure_ascii=False,
                ),
                flush=True,
            )
    finally:
        dist.destroy_process_group()


def _spawn_worker(local_rank: int, world: int, args: argparse.Namespace) -> None:
    run_rank(local_rank, world, local_rank, args)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lib", type=Path, default=Path(__file__).with_name("urma_bench_connect.so"))
    parser.add_argument("--mode", choices=("inspect", "connect"), default="connect")
    parser.add_argument("--world", type=int, default=0, help="Local spawn world size (0 -> use RANK/WORLD_SIZE env)")
    parser.add_argument("--ranks-per-host", type=int, default=8)
    parser.add_argument("--single-node-clos", action="store_true", help="Treat single-node peers as CLOS peers")
    parser.add_argument("--cores", type=int, default=16)
    parser.add_argument("--six-groups", type=int, default=1, help="n groups of 16 six-port jetties (n * cores)")
    parser.add_argument("--two-groups", type=int, default=0, help="m groups of 16 two-port jetties (0 or 1)")
    parser.add_argument("--with-two-port", action="store_true", help="Shorthand for --two-groups 1")
    parser.add_argument("--fullmesh", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--dtype", choices=("bf16", "fp8_scale"), default="bf16")
    parser.add_argument("--hidden", type=int, default=5120)
    parser.add_argument("--bs", type=int, default=512)
    parser.add_argument("--experts-per-rank", type=int, default=6)
    parser.add_argument("--buffer-tag", type=str, default="ub0")
    parser.add_argument("--root-info-path", type=str, default="")
    parser.add_argument("--topo-file-path", type=str, default="")
    parser.add_argument("--timeout", type=int, default=300)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)
    if args.with_two_port and args.two_groups == 0:
        args.two_groups = 1
    if args.cores <= 0 or args.six_groups < 0 or args.two_groups < 0:
        parser.error("--cores must be > 0 and jetty group counts must be >= 0")
    if args.six_groups == 0 and args.two_groups == 0 and not args.fullmesh:
        parser.error("at least one plane must be enabled")
    return args


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.world > 0:
        import torch.multiprocessing as mp

        if "MASTER_ADDR" not in os.environ:
            os.environ["MASTER_ADDR"] = "127.0.0.1"
        if "MASTER_PORT" not in os.environ:
            with socket.socket() as sock:
                sock.bind(("", 0))
                os.environ["MASTER_PORT"] = str(sock.getsockname()[1])
        mp.spawn(_spawn_worker, args=(args.world, args), nprocs=args.world)
        return 0

    rank = int(os.environ["RANK"])
    world = int(os.environ["WORLD_SIZE"])
    local_rank = int(os.environ.get("LOCAL_RANK", str(rank % args.ranks_per_host)))
    run_rank(rank, world, local_rank, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
