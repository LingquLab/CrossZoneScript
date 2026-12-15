"""Same single-worker payload, compared through HCCL/default IPC/multi-port IPC."""
import argparse
from datetime import timedelta
import json
import os
from pathlib import Path
import statistics
import sys

parser = argparse.ArgumentParser()
parser.add_argument("--output", type=Path, required=True)
parser.add_argument("--modes", nargs="+", choices=["hccl", "ipc_default", "ipc_multi_port"],
                    default=["hccl", "ipc_default", "ipc_multi_port"])
parser.add_argument("--clock-timeout-ms", type=int, default=15000)
args = parser.parse_args()
import torch
import torch_npu
import torch.distributed as dist
from deep_gemm import _C
from mapping import Mapping, load_library

local = int(os.environ["LOCAL_RANK"])
torch.npu.set_device(local)
dist.init_process_group("hccl", timeout=timedelta(seconds=100))
group = dist.group.WORLD
rank = group.rank()
base = Path("/dev/shm/ep16-send-4abdd6b8-v1-node" + str(rank // 8))
sys.path.insert(0, str(base / "src/tests/ep16_send"))
from model import payload, ROW_BYTES, SOURCE_BYTES, BUFFER_BYTES
from alignment import TileXRAlign


class ProbeAlign(TileXRAlign):
    def __init__(self, group):
        from tilexr import clock
        self.group, self.lead_us = group, 200000
        self.session = clock.Session(rank=group.rank(), world_size=group.size(),
                                     device=torch.npu.current_device(),
                                     endpoint="7.248.102.57:49716", domain=100,
                                     transport="memory", timeout_ms=args.clock_timeout_ms)

out = args.output / ("rank%02d" % rank)
out.mkdir(parents=True, exist_ok=False)
comm = group._get_backend(torch.device("npu", local)).get_hccl_comm_name(rank)
arena = _C.SymmBuffer(rank, 16, comm, BUFFER_BYTES)
ticks = torch.empty((16, 64), dtype=torch.int64, device="npu")
align = ProbeAlign(group)
library = load_library(Path(__file__).resolve().parents[1] / "ipc_bridge.so")
summary, mapping = [], None


def gather(value):
    rows = [None] * 16
    dist.all_gather_object(rows, value)
    return rows


try:
    _C._ep16_send_warmup()
    for mode in args.modes:
        if mode != "hccl":
            if mapping is None:
                mapping = Mapping(library, gather, rank, local, arena)
            mapping.open(multi_port=mode == "ipc_multi_port")
        for senders in [1, 8]:
            for peer in [8, 12]:
                samples = []
                for iteration in range(13):
                    tag = peer + senders * 16 + iteration
                    source = b"".join(payload(rank, token, tag) for token in range(64))
                    reference = bytearray(BUFFER_BYTES - SOURCE_BYTES)
                    if rank == peer:
                        for sender in range(senders):
                            for ordinal in range(12):
                                token = (peer + ordinal * 16) // 6
                                offset = (sender % 8 * 24 + ordinal) * ROW_BYTES
                                reference[offset:offset + ROW_BYTES] = payload(sender, token, tag)
                    expected = torch.tensor(list(reference), dtype=torch.int8)
                    arena.buffer[:SOURCE_BYTES].copy_(torch.tensor(list(source), dtype=torch.int8, device="npu"))
                    arena.buffer[SOURCE_BYTES:].zero_()
                    ticks.zero_()
                    ipc = mode != "hccl"
                    ticks[0, 63] = peer | (senders << 8) | (int(ipc) << 16)
                    if ipc and rank < 8:
                        delta = mapping.pointers[peer] - arena.buffer.data_ptr()
                        assert -(1 << 63) <= delta < (1 << 63)
                        ticks[0, 16 + peer] = delta
                    torch.npu.current_stream().synchronize()
                    dist.barrier()
                    with align.launch("ipc_path_probe") as (info, before):
                        before()
                        _C._ep16_send(arena, rank, 0, ticks, False)
                    torch.npu.synchronize()
                    dist.barrier()
                    raw = ticks.cpu().tolist()
                    valid = torch.equal(arena.buffer[SOURCE_BYTES:].cpu(), expected)
                    active = rank < senders
                    row = dict(rank=rank, valid=valid, active=active, **info)
                    if active:
                        row.update(start=raw[0][0] + info["offset_cycles"],
                                   end=raw[0][1] + info["offset_cycles"])
                    rows = gather(row)
                    assert all(r["valid"] for r in rows), "payload validation failed"
                    assert len({r["reference_cycle"] for r in rows}) == 1
                    writers = [r for r in rows if r["active"]]
                    assert len(writers) == senders
                    duration = (max(r["end"] for r in writers) -
                                min(r["start"] for r in writers)) / info["cycles_per_us"]
                    assert duration > 0
                    if iteration >= 3:
                        samples.append(dict(global_us=duration, local_max_us=max(
                            (r["end"] - r["start"]) / info["cycles_per_us"] for r in writers),
                            valid=True, sender_count=senders, peer=peer,
                            error_bound_max_us=max(r["error_bound_cycles"] for r in rows) /
                            info["cycles_per_us"]))
                record = dict(mode=mode, peer=peer, senders=senders, bytes_per_sender=61440,
                              samples=10, p50_us=statistics.median(r["global_us"] for r in samples),
                              min_us=min(r["global_us"] for r in samples),
                              max_us=max(r["global_us"] for r in samples),
                              status="PASS")
                summary.append(record)
                (out / (mode + "-peer%d-senders%d.json" % (peer, senders))).write_text(json.dumps(samples))
                (out / "partial-summary.json").write_text(json.dumps(summary))
        if mode != "hccl":
            dist.barrier()
            torch.npu.synchronize()
            mapping.close()
    if mapping is not None:
        mapping.finish()
        mapping = None
    assert len(summary) == len(args.modes) * 4 and all(r["samples"] == 10 for r in summary)
    (out / "summary.json").write_text(json.dumps(summary))
    if rank == 0:
        print(json.dumps(summary), flush=True)
except Exception as exc:
    (out / "failure.json").write_text(json.dumps(dict(error=str(exc)[:1600],
                                                      completed_cases=len(summary))))
    raise
finally:
    align.close()
    dist.destroy_process_group()
