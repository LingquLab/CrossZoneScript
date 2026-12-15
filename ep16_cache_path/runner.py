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
import ctypes
out = args.output / ("rank%02d" % int(os.environ["RANK"]))
out.mkdir(parents=True, exist_ok=False)
observer = ctypes.CDLL(str(Path(__file__).resolve().parents[1] / "signal_observer.so"))
observer.ep16_observe_sigterm.argtypes = [ctypes.c_char_p]
observer.ep16_observe_sigterm.restype = ctypes.c_int
signal_log = str(out / "sigterm-origin.log").encode()
assert observer.ep16_observe_sigterm(signal_log) == 0

def checkpoint(stage, **fields):
    import time
    assert observer.ep16_observe_sigterm(signal_log) == 0
    (out / "progress.json").write_text(json.dumps(dict(stage=stage, pid=os.getpid(),
                                                       time=time.time(), **fields)))

checkpoint("torch_importing")
import torch
import torch_npu
import torch.distributed as dist
from deep_gemm import _C
sys.path.insert(0, "/dev/shm/ep16-send-4abdd6b8-v1-node" +
                str(int(os.environ["RANK"]) // 8) + "/src/tests/ep16_send")
from model import payload, ROW_BYTES, SOURCE_BYTES, BUFFER_BYTES
from alignment import TileXRAlign

class ProbeAlign(TileXRAlign):
    def __init__(self, group):
        from tilexr import clock
        self.group, self.lead_us = group, 200000
        self.session = clock.Session(rank=group.rank(), world_size=group.size(),
            device=torch.npu.current_device(), endpoint="7.248.102.57:49716",
            domain=100, transport="memory", timeout_ms=15000)


local = int(os.environ["LOCAL_RANK"])
checkpoint("device_initializing")
torch.npu.set_device(local)
checkpoint("group_initializing")
dist.init_process_group("hccl", timeout=timedelta(seconds=100))
group = dist.group.WORLD
rank = group.rank()
comm = group._get_backend(torch.device("npu", local)).get_hccl_comm_name(rank)
checkpoint("arena_initializing")
arena = _C.SymmBuffer(rank, 16, comm, BUFFER_BYTES)
ticks = torch.empty((16, 64), dtype=torch.int64, device="npu")
checkpoint("clock_initializing")
align = ProbeAlign(group)
checkpoint("jit_compiling")
_C._ep16_send_warmup()
assert observer.ep16_observe_sigterm(signal_log) == 0
checkpoint("ready")
summary = []


def gather(value):
    rows = [None] * 16
    dist.all_gather_object(rows, value)
    return rows


try:
    for policy, senders in [(0, 1), (1, 1)]:
        for peer in [8, 12]:
            samples = []
            for iteration in range(13):
                checkpoint("payload_preparing", policy=policy, peer=peer, iteration=iteration)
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
                ticks[0, 63] = peer | (senders << 8) | (policy << 16)
                torch.npu.current_stream().synchronize()
                dist.barrier()
                checkpoint("clock_aligning", policy=policy, peer=peer, iteration=iteration)
                with align.launch("probe") as (info, before):
                    before()
                    _C._ep16_send(arena, rank, 0, ticks, False)
                torch.npu.synchronize()
                dist.barrier()
                checkpoint("verifying", policy=policy, peer=peer, iteration=iteration)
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
            record = dict(store_policy="NOTALLOC_CLEAN" if policy else "NORMAL_FIRST_VICTIM",peer=peer,senders=senders,bytes_per_sender=61440,samples=10,
                          p50_us=statistics.median(r["global_us"] for r in samples),
                          min_us=min(r["global_us"] for r in samples),
                          max_us=max(r["global_us"] for r in samples),
                          local_max_p50_us=statistics.median(r["local_max_us"] for r in samples),
                          status="PASS")
            summary.append(record)
            (out / ("policy%d-peer%d-senders%d.json" % (policy, peer, senders))).write_text(json.dumps(samples))
    checkpoint("measurements_complete")
    (out / "measurement-summary.json").write_text(json.dumps(summary))
    if rank == 0:
        print(json.dumps(summary), flush=True)
finally:
    import faulthandler
    with (out / "shutdown-stack.log").open("w") as log:
        faulthandler.dump_traceback_later(25, file=log)
        (out / "shutdown.json").write_text(json.dumps(dict(stage="clock_closing")))
        align.close()
        (out / "shutdown.json").write_text(json.dumps(dict(stage="group_closing")))
        dist.destroy_process_group()
        (out / "shutdown.json").write_text(json.dumps(dict(stage="closed")))
        faulthandler.cancel_dump_traceback_later()
    if len(summary) == 4:
        (out / "summary.json").write_text(json.dumps(summary))
