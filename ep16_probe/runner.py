"""Controlled single-worker writes to peers 8 and 12, with 1 or 8 senders."""
import argparse
from datetime import timedelta
import hashlib
import json
import os
from pathlib import Path
import statistics
import sys

parser = argparse.ArgumentParser()
parser.add_argument("--output", type=Path, required=True)
args = parser.parse_args()
import torch
import torch_npu
import torch.distributed as dist
from deep_gemm import _C
sys.path.insert(0, "/dev/shm/ep16-send-4abdd6b8-v1-node" +
                str(int(os.environ["RANK"]) // 8) + "/src/tests/ep16_send")
from model import payload, ROW_BYTES, SOURCE_BYTES, BUFFER_BYTES
from alignment import TileXRAlign

local = int(os.environ["LOCAL_RANK"])
torch.npu.set_device(local)
dist.init_process_group("hccl", timeout=timedelta(seconds=100))
group = dist.group.WORLD
rank = group.rank()
out = args.output / ("rank%02d" % rank)
out.mkdir(parents=True, exist_ok=False)
comm = group._get_backend(torch.device("npu", local)).get_hccl_comm_name(rank)
arena = _C.SymmBuffer(rank, 16, comm, BUFFER_BYTES)
ticks = torch.empty((16, 64), dtype=torch.int64, device="npu")
align = TileXRAlign(group, 200000, "7.248.102.57:49716", 100, "memory")
_C._ep16_send_warmup()
summary = []


def gather(value):
    rows = [None] * 16
    dist.all_gather_object(rows, value)
    return rows


try:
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
                ticks[0, 63] = peer | (senders << 8)
                torch.npu.current_stream().synchronize()
                dist.barrier()
                with align.launch("probe") as (info, before):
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
            record = dict(peer=peer,senders=senders,bytes_per_sender=61440,samples=10,
                          p50_us=statistics.median(r["global_us"] for r in samples),
                          min_us=min(r["global_us"] for r in samples),
                          max_us=max(r["global_us"] for r in samples),
                          local_max_p50_us=statistics.median(r["local_max_us"] for r in samples),
                          status="PASS")
            summary.append(record)
            (out / ("peer%d-senders%d.json" % (peer, senders))).write_text(json.dumps(samples))
    (out / "summary.json").write_text(json.dumps(summary))
    if rank == 0:
        print(json.dumps(summary), flush=True)
finally:
    align.close()
    dist.destroy_process_group()
