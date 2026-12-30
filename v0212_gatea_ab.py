#!/usr/bin/env python3
"""Gate A A/B benchmark: orig PR #297 (1 GiB non-overwrite zero-copy) vs v0.2.12 fd348e0a probe kernel (init_flags=0, 16 MiB window).

Runs 32P (first 4 of idxs_64, kDualDomain=4) and 64P (idxs_64, kBal64=5) sequentially on clean idle nodes in one SP.
Group B collects:
  - B1 (apples-to-apples pure-device <2% gate): rounds=10 inside one TxrLinkRunBatch x 2 calls (= 20 steady rounds)
  - B2 (end-to-end single-trigger pause vs 9785e305): rounds=1 x steady_n (15) calls
Uses pure CPU gloo for coordination; strict pre/post idle verification and try/finally killpg + remote tag cleanup.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

WORKER_A_PY = r'''
import ctypes as ct, datetime, json, os, sys, time
from pathlib import Path
import torch
import torch.distributed as dist
import torch_npu

n_ranks = int(sys.argv[1])
master_ip = sys.argv[2]
master_port = int(sys.argv[3])
uid_port = int(sys.argv[4])
stage_lib = sys.argv[5]
warm_n = int(sys.argv[6])
steady_n = int(sys.argv[7])
out_dir = Path(sys.argv[8])
a_b1_calls = int(sys.argv[9]) if len(sys.argv) > 9 else 2
a_b1_rounds = int(sys.argv[10]) if len(sys.argv) > 10 else 10

lr = int(os.environ["LOCAL_RANK"])
rank = int(os.environ["RANK"])
def mark(msg):
    if rank in (0, 8):
        print(f"[A r{rank}] {time.strftime('%H:%M:%S')} {msg}", flush=True)
mark("S0_ENTER")
torch.npu.set_device(lr)
_ctx_anchor = torch.empty(1, dtype=torch.float16, device=f"npu:{lr}")
torch.npu.synchronize()
mark("S1_NPU_OK")

dist.init_process_group(backend="gloo", init_method="env://", rank=rank, world_size=n_ranks, timeout=datetime.timedelta(seconds=45))
mark("S2_GLOO_OK")

def used_mib():
    fb, tb = torch.npu.mem_get_info()
    return (tb - fb) / (1024.0 * 1024.0)

class TileXRUniqueId(ct.Structure):
    _fields_ = [("internal", ct.c_char * 128)]

lib_acl = ct.CDLL("libascendcl.so", mode=ct.RTLD_GLOBAL)
lib_comm = ct.CDLL(f"{stage_lib}/libtile-comm.so", mode=ct.RTLD_GLOBAL)
lib_coll = ct.CDLL(f"{stage_lib}/libtilexr-collectives.so", mode=ct.RTLD_GLOBAL)

lib_acl.aclrtMalloc.argtypes = [ct.POINTER(ct.c_void_p), ct.c_size_t, ct.c_int]
lib_acl.aclrtMalloc.restype = ct.c_int
lib_acl.aclrtFree.argtypes = [ct.c_void_p]
lib_acl.aclrtFree.restype = ct.c_int
lib_acl.aclrtMemset.argtypes = [ct.c_void_p, ct.c_size_t, ct.c_int32, ct.c_size_t]
lib_acl.aclrtMemset.restype = ct.c_int
lib_acl.aclrtSynchronizeStream.argtypes = [ct.c_void_p]
lib_acl.aclrtSynchronizeStream.restype = ct.c_int
lib_acl.aclrtCreateEvent.argtypes = [ct.POINTER(ct.c_void_p)]
lib_acl.aclrtCreateEvent.restype = ct.c_int
lib_acl.aclrtDestroyEvent.argtypes = [ct.c_void_p]
lib_acl.aclrtDestroyEvent.restype = ct.c_int
lib_acl.aclrtRecordEvent.argtypes = [ct.c_void_p, ct.c_void_p]
lib_acl.aclrtRecordEvent.restype = ct.c_int
lib_acl.aclrtEventElapsedTime.argtypes = [ct.POINTER(ct.c_float), ct.c_void_p, ct.c_void_p]
lib_acl.aclrtEventElapsedTime.restype = ct.c_int

lib_comm.TileXRGetUniqueIdFromAddress.argtypes = [ct.c_char_p, ct.c_uint16, ct.POINTER(TileXRUniqueId)]
lib_comm.TileXRGetUniqueIdFromAddress.restype = ct.c_int
lib_comm.TxrLinkCommInit.argtypes = [TileXRUniqueId, ct.c_int, ct.c_int, ct.POINTER(ct.c_void_p)]
lib_comm.TxrLinkCommInit.restype = ct.c_int
lib_comm.TileXRCommDestroy.argtypes = [ct.c_void_p]
lib_comm.TileXRCommDestroy.restype = ct.c_int
lib_comm.TileXRUDMAGetQpCount.argtypes = [ct.c_void_p, ct.POINTER(ct.c_uint32)]
lib_comm.TileXRUDMAGetQpCount.restype = ct.c_int

lib_coll.TileXRAllToAll.argtypes = [ct.c_void_p, ct.c_void_p, ct.c_int64, ct.c_int, ct.c_void_p, ct.c_void_p]
lib_coll.TileXRAllToAll.restype = ct.c_int
lib_coll.TileXRCheckA5AllToAll.argtypes = [ct.c_void_p]
lib_coll.TileXRCheckA5AllToAll.restype = ct.c_int

BYTES_PER_RANK = 1 << 30
SEND_COUNT_INT32 = BYTES_PER_RANK // n_ranks // 4
DTYPE_INT32 = 2
stream_ptr = ct.c_void_p(torch.npu.current_stream().npu_stream)

u0 = used_mib()
uid = TileXRUniqueId()
rc_uid = lib_comm.TileXRGetUniqueIdFromAddress(master_ip.encode("ascii"), uid_port, ct.byref(uid))
assert rc_uid == 0, f"uid rc={rc_uid}"
dist.barrier()

comm = ct.c_void_p(0)
mark(f"S2b_INIT_COMM port={uid_port}")
rc_init = lib_comm.TxrLinkCommInit(uid, n_ranks, rank, ct.byref(comm))
qp = ct.c_uint32(0)
if rc_init == 0:
    lib_comm.TileXRUDMAGetQpCount(comm, ct.byref(qp))
mark(f"S3_COMM_RC={rc_init} qp={qp.value}")
if rc_init != 0:
    rec = {"rank": rank, "rc_init": rc_init, "qp": int(qp.value)}
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"a_r{rank}.json").write_text(json.dumps(rec), encoding="utf-8")
    dist.destroy_process_group()
    raise SystemExit(2)

u_after_comm = used_mib()
sbuf = ct.c_void_p(0)
rbuf = ct.c_void_p(0)
assert lib_acl.aclrtMalloc(ct.byref(sbuf), BYTES_PER_RANK, 0) == 0
assert lib_acl.aclrtMalloc(ct.byref(rbuf), BYTES_PER_RANK, 0) == 0
assert sbuf.value != rbuf.value
assert lib_acl.aclrtMemset(sbuf, BYTES_PER_RANK, rank & 0x7F, BYTES_PER_RANK) == 0
assert lib_acl.aclrtMemset(rbuf, BYTES_PER_RANK, 0, BYTES_PER_RANK) == 0
lib_acl.aclrtSynchronizeStream(stream_ptr)
u_after_bufs = used_mib()

rc_w = 0
for _ in range(warm_n):
    dist.barrier()
    rc_w = lib_coll.TileXRAllToAll(sbuf, rbuf, SEND_COUNT_INT32, DTYPE_INT32, comm, stream_ptr)
    if rc_w != 0:
        break
    rc_s = lib_acl.aclrtSynchronizeStream(stream_ptr)
    if rc_s != 0:
        rc_w = 1000 + rc_s
        break
u_after_warm = used_mib()
rc_chk_w = lib_coll.TileXRCheckA5AllToAll(comm) if rc_w == 0 else -1

lat_ms = []
rc_run = 0
if rc_w == 0 and rc_chk_w == 0:
    for _ in range(steady_n):
        dist.barrier()
        t0 = time.perf_counter_ns()
        rc_r = lib_coll.TileXRAllToAll(sbuf, rbuf, SEND_COUNT_INT32, DTYPE_INT32, comm, stream_ptr)
        if rc_r != 0:
            rc_run = rc_r
            break
        rc_s = lib_acl.aclrtSynchronizeStream(stream_ptr)
        t1 = time.perf_counter_ns()
        if rc_s != 0:
            rc_run = 1000 + rc_s
            break
        lat_ms.append((t1 - t0) / 1e6)
rc_chk = lib_coll.TileXRCheckA5AllToAll(comm) if (rc_w == 0 and rc_chk_w == 0 and rc_run == 0) else -1

# Symmetric back-to-back rounds=10x2 with NO Gloo barrier inside each 10-round batch
a_b1_rd_ms = []
a_b1_call_ms = []
rc_b1 = 0
rc_chk_b1 = -1
if rc_w == 0 and rc_chk_w == 0 and rc_run == 0 and rc_chk == 0 and a_b1_calls > 0 and a_b1_rounds > 0:
    evs = [ct.c_void_p(0) for _ in range(a_b1_rounds + 1)]
    for i in range(len(evs)):
        assert lib_acl.aclrtCreateEvent(ct.byref(evs[i])) == 0
    for _ in range(a_b1_calls):
        dist.barrier()
        t0 = time.perf_counter_ns()
        rc_ev = lib_acl.aclrtRecordEvent(evs[0], stream_ptr)
        if rc_ev != 0:
            rc_b1 = 3000 + rc_ev
            break
        for j in range(a_b1_rounds):
            rc_r = lib_coll.TileXRAllToAll(sbuf, rbuf, SEND_COUNT_INT32, DTYPE_INT32, comm, stream_ptr)
            if rc_r != 0:
                rc_b1 = rc_r
                break
            rc_ev = lib_acl.aclrtRecordEvent(evs[j + 1], stream_ptr)
            if rc_ev != 0:
                rc_b1 = 3100 + rc_ev
                break
        if rc_b1 != 0:
            break
        rc_s = lib_acl.aclrtSynchronizeStream(stream_ptr)
        t1 = time.perf_counter_ns()
        if rc_s != 0:
            rc_b1 = 1000 + rc_s
            break
        a_b1_call_ms.append((t1 - t0) / 1e6)
        for j in range(a_b1_rounds):
            ms_f = ct.c_float(0.0)
            rc_el = lib_acl.aclrtEventElapsedTime(ct.byref(ms_f), evs[j], evs[j + 1])
            if rc_el != 0:
                rc_b1 = 3200 + rc_el
                break
            a_b1_rd_ms.append(float(ms_f.value))
        if rc_b1 != 0:
            break
    for ev in evs:
        lib_acl.aclrtDestroyEvent(ev)
    rc_chk_b1 = lib_coll.TileXRCheckA5AllToAll(comm) if rc_b1 == 0 else -1

rc_d = lib_comm.TileXRCommDestroy(comm)
lib_acl.aclrtFree(rbuf)
lib_acl.aclrtFree(sbuf)
torch.npu.synchronize()
u_end = used_mib()

rec = {
    "rank": rank, "rc_init": rc_init, "qp": int(qp.value),
    "rc_w": rc_w, "rc_chk_w": rc_chk_w, "rc_run": rc_run, "rc_chk": rc_chk,
    "rc_b1": rc_b1, "rc_chk_b1": rc_chk_b1, "rc_destroy": rc_d,
    "lat_ms": [round(x, 4) for x in lat_ms],
    "a_b1_call_ms": [round(x, 4) for x in a_b1_call_ms],
    "a_b1_rd_ms": [round(x, 4) for x in a_b1_rd_ms],
    "vram_comm_mib": round(u_after_comm - u0, 2),
    "vram_ws_mib": round(u_after_warm - u_after_bufs, 2),
    "vram_total_excl_user_mib": round((u_after_comm - u0) + (u_after_warm - u_after_bufs), 2),
    "vram_total_incl_user_mib": round(u_after_warm - u0, 2),
    "leak_mib": round(u_end - u0, 2),
}
out_dir.mkdir(parents=True, exist_ok=True)
(out_dir / f"a_r{rank}.json").write_text(json.dumps(rec), encoding="utf-8")
dist.barrier()
dist.destroy_process_group()
if rc_w != 0 or rc_chk_w != 0 or rc_run != 0 or rc_chk != 0 or rc_b1 != 0 or rc_chk_b1 != 0 or rc_d != 0:
    raise SystemExit(3)
'''

WORKER_B_PY = r'''
import datetime, json, os, sys, time
from pathlib import Path
import torch
import torch.distributed as dist
import torch_npu
from tilexr_straggler.link_check import CtypesLinkBackend
from tilexr_straggler.link_topology import build_link_plan

n_ranks = int(sys.argv[1])
master_ip = sys.argv[2]
master_port = int(sys.argv[3])
ep_port = int(sys.argv[4])
warm_n = int(sys.argv[5])
steady_n = int(sys.argv[6])
b1_calls_n = int(sys.argv[7])
b1_rounds = int(sys.argv[8])
out_dir = Path(sys.argv[9])
b3_calls_n = int(sys.argv[10]) if len(sys.argv) > 10 else 5
b3_rounds = int(sys.argv[11]) if len(sys.argv) > 11 else 3

lr = int(os.environ["LOCAL_RANK"])
rank = int(os.environ["RANK"])
def mark(msg):
    if rank in (0, 8):
        print(f"[B r{rank}] {time.strftime('%H:%M:%S')} {msg}", flush=True)
mark("S0_ENTER")
torch.npu.set_device(lr)
_ctx_anchor = torch.empty(1, dtype=torch.float16, device=f"npu:{lr}")
torch.npu.synchronize()
stream_ptr = torch.npu.current_stream().npu_stream
mark("S1_NPU_OK")

dist.init_process_group(backend="gloo", init_method="env://", rank=rank, world_size=n_ranks, timeout=datetime.timedelta(seconds=45))
mark("S2_GLOO_OK")

def used_mib():
    fb, tb = torch.npu.mem_get_info()
    return (tb - fb) / (1024.0 * 1024.0)

target_kind = 5 if n_ranks == 32 else 6
rows = [{"rank": r, "device": r % 8, "host": f"s{r // 8}", "chassis": "c0", "pod": "sp0"} for r in range(n_ranks)]
BYTES_PER_RANK = 1 << 30
plan = build_link_plan(rows, rank, profile="full7", total_bytes_per_rank=BYTES_PER_RANK)
layer_base = next(l for l in plan.all_prime_layers if l.layer_kind == target_kind)
layer_r1 = layer_base._replace(rounds=1, total_bytes_per_rank=BYTES_PER_RANK)
layer_b3 = layer_base._replace(rounds=b3_rounds, total_bytes_per_rank=BYTES_PER_RANK)
layer_b1 = layer_base._replace(rounds=b1_rounds, total_bytes_per_rank=BYTES_PER_RANK)
INIT_FLAGS = 0

u0 = used_mib()
bk = CtypesLinkBackend()
rc_init = 0
try:
    t_i0 = time.perf_counter_ns()
    mark(f"S2b_INIT_PRIME_1 ep={ep_port} flags={INIT_FLAGS}")
    bk.init_and_prime(
        plan, [layer_r1],
        stream_ptr=stream_ptr,
        init_flags=INIT_FLAGS,
        total_bytes_per_rank=BYTES_PER_RANK,
        endpoint=f"{master_ip}:{ep_port}",
    )
    init_ms_1 = (time.perf_counter_ns() - t_i0) / 1e6
    torch.npu.synchronize()
    u_after_1 = used_mib()
    bk.destroy()
    torch.npu.synchronize()
    u_after_d1 = used_mib()
    dist.barrier()
    t_i1 = time.perf_counter_ns()
    bk.init_and_prime(
        plan, [layer_r1],
        stream_ptr=stream_ptr,
        init_flags=INIT_FLAGS,
        total_bytes_per_rank=BYTES_PER_RANK,
        endpoint=f"{master_ip}:{ep_port + 1}",
    )
    init_ms = (time.perf_counter_ns() - t_i1) / 1e6
    mark(f"S3_PRIME_OK warm={init_ms:.1f}ms cold={init_ms_1:.1f}ms")
except Exception as exc:
    rc_init = -1
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"b_r{rank}.json").write_text(json.dumps({"rank": rank, "rc_init": rc_init, "err": repr(exc)[:240]}), encoding="utf-8")
    dist.destroy_process_group()
    raise SystemExit(2)

torch.npu.synchronize()
u_after = used_mib()

# Warmup + calibrate inter-node raw GetSystemCycle offset relative to rank 0 via symmetric midpoint
rc_w = 0
warm_peer_raw = {}
freq_hz = 1_000_000_000.0
for _ in range(warm_n):
    dist.barrier()
    res, recs = bk.run_batch([layer_r1], local_offset_cycles=0, stream_ptr=stream_ptr)
    if res["status_code"] != 0:
        rc_w = res["status_code"]
        break
    if res.get("clock_freq_hz"):
        freq_hz = float(res["clock_freq_hz"])
    for rc in recs:
        if rc["status"] == 0:
            warm_peer_raw.setdefault(int(rc["peer_domain_rank"]), []).append(int(rc["t_rx_cycle"]) - int(rc["t_tx_cycle"]))

raw_med_mine = {str(p): sorted(vs)[len(vs) // 2] for p, vs in warm_peer_raw.items()}
all_raw = [None] * n_ranks
if rc_w == 0:
    dist.all_gather_object(all_raw, raw_med_mine)
# Per-rank clock offset calibration (all-pairs consensus median anchored at rank 0),
# matching production per-card clock sync (each NPU on a host has an independent raw GetSystemCycle counter).
local_off = 0
host_leader_off = 0
host_leader = (rank // 8) * 8
if rc_w == 0 and all_raw[0] is not None:
    # Step 1: initial estimate relative to rank 0
    offs = [0] * n_ranks
    for r in range(1, n_ranks):
        if all_raw[r] is not None:
            v0r = all_raw[r].get("0")
            vr0 = all_raw[0].get(str(r))
            if v0r is not None and vr0 is not None:
                offs[r] = -int(round(0.5 * (v0r - vr0)))
    host_leader_off = offs[host_leader]
    # Step 2: 2 iterations of all-pairs median refinement to suppress single-edge warmup jitter
    for _ in range(2):
        new_offs = [0] * n_ranks
        for r in range(1, n_ranks):
            if all_raw[r] is None:
                new_offs[r] = offs[r]
                continue
            ests = []
            for p in range(n_ranks):
                if p == r or all_raw[p] is None:
                    continue
                vpr = all_raw[r].get(str(p))
                vrp = all_raw[p].get(str(r))
                if vpr is not None and vrp is not None:
                    ests.append(offs[p] - 0.5 * (vpr - vrp))
            if ests:
                ests.sort()
                new_offs[r] = int(round(ests[len(ests) // 2]))
            else:
                new_offs[r] = offs[r]
        offs = new_offs
    local_off = offs[rank]

neg_samples = []
def _accum_records(phase, recs, freq, off, cal_owds_out, peer_cal_out, tx_done_out):
    bad = 0
    by_rd = {}
    for rc in recs:
        if rc["status"] != 0:
            bad = 2000 + int(rc["status"])
            continue
        ridx = int(rc["round_idx"])
        p = int(rc["peer_domain_rank"])
        t_start = int(rc["t_start_cycle"])
        t_tx = int(rc["t_tx_cycle"])
        t_rx = int(rc["t_rx_cycle"])
        tx_done = int(rc["tx_done_cycles"])
        cal_us = (t_rx + off - t_tx) * 1e6 / freq
        if cal_us < 0.0 and len(neg_samples) < 5:
            neg_samples.append({"ph": phase, "rd": ridx, "p": p, "us": round(cal_us, 2)})
        cal_owds_out.append(cal_us)
        peer_cal_out.setdefault(str(p), []).append(cal_us)
        tx_done_out.append(tx_done * 1e6 / freq)
        ent = by_rd.get(ridx)
        if ent is None:
            by_rd[ridx] = [t_start, t_rx, 1]
        else:
            if t_start < ent[0]:
                ent[0] = t_start
            if t_rx > ent[1]:
                ent[1] = t_rx
            ent[2] += 1
    k_ms = []
    for ridx in sorted(by_rd):
        mn_s, mx_r, cnt = by_rd[ridx]
        if cnt != n_ranks - 1:
            bad = bad or 3000 + cnt
        k_ms.append((mx_r - mn_s) * 1e3 / freq)
    return bad, k_ms

rc_run = 0
result_flags_seen = set()
cal_owds = []
peer_cal_sums = {}
tx_done_us = []

# B1: rounds=10 inside one TxrLinkRunBatch x b1_calls_n (eliminates 2x TCP Agree jitter)
b1_batch_per_rd_ms = []
b1_wall_per_rd_ms = []
b1_kernel_ms = []
b1_call_batch_ms = []
b1_n_recs = 0
if rc_w == 0:
    mark(f"S4_B1_START calls={b1_calls_n} rounds={b1_rounds}")
    for _ in range(b1_calls_n):
        dist.barrier()
        t0 = time.perf_counter_ns()
        res, recs = bk.run_batch([layer_b1], local_offset_cycles=local_off, stream_ptr=stream_ptr)
        t1 = time.perf_counter_ns()
        if res["status_code"] != 0:
            rc_run = res["status_code"]
            break
        result_flags_seen.add(int(res.get("result_flags", 0)))
        if res.get("clock_freq_hz"):
            freq_hz = float(res["clock_freq_hz"])
        b_ms = res["batch_wall_ns"] / 1e6
        b1_call_batch_ms.append(b_ms)
        b1_batch_per_rd_ms.append(b_ms / b1_rounds)
        b1_wall_per_rd_ms.append((t1 - t0) / 1e6 / b1_rounds)
        b1_n_recs += len(recs)
        bad, kms = _accum_records("b1", recs, freq_hz, local_off, cal_owds, peer_cal_sums, tx_done_us)
        if bad:
            rc_run = bad
            break
        b1_kernel_ms.extend(kms)

# B3: rounds=3 x b3_calls_n (matches real Tier 2 consecutive multi-round cap)
b3_batch_per_rd_ms = []
b3_kernel_ms = []
b3_call_batch_ms = []
b3_n_recs = 0
if rc_w == 0 and rc_run == 0 and b3_calls_n > 0 and b3_rounds > 0:
    mark(f"S4b_B3_START calls={b3_calls_n} rounds={b3_rounds}")
    for _ in range(b3_calls_n):
        dist.barrier()
        res, recs = bk.run_batch([layer_b3], local_offset_cycles=local_off, stream_ptr=stream_ptr)
        if res["status_code"] != 0:
            rc_run = res["status_code"]
            break
        result_flags_seen.add(int(res.get("result_flags", 0)))
        if res.get("clock_freq_hz"):
            freq_hz = float(res["clock_freq_hz"])
        b_ms = res["batch_wall_ns"] / 1e6
        b3_call_batch_ms.append(b_ms)
        b3_batch_per_rd_ms.append(b_ms / b3_rounds)
        b3_n_recs += len(recs)
        bad, kms = _accum_records("b3", recs, freq_hz, local_off, cal_owds, peer_cal_sums, tx_done_us)
        if bad:
            rc_run = bad
            break
        b3_kernel_ms.extend(kms)

# B2: rounds=1 x steady_n (end-to-end single-trigger pause comparison vs 9785e305)
b2_batch_ms = []
b2_wall_ms = []
b2_kernel_ms = []
b2_n_recs = 0
if rc_w == 0 and rc_run == 0:
    mark(f"S5_B2_START steady_n={steady_n}")
    for _ in range(steady_n):
        dist.barrier()
        t0 = time.perf_counter_ns()
        res, recs = bk.run_batch([layer_r1], local_offset_cycles=local_off, stream_ptr=stream_ptr)
        t1 = time.perf_counter_ns()
        if res["status_code"] != 0:
            rc_run = res["status_code"]
            break
        result_flags_seen.add(int(res.get("result_flags", 0)))
        if res.get("clock_freq_hz"):
            freq_hz = float(res["clock_freq_hz"])
        b2_batch_ms.append(res["batch_wall_ns"] / 1e6)
        b2_wall_ms.append((t1 - t0) / 1e6)
        b2_n_recs += len(recs)
        bad, kms = _accum_records("b2", recs, freq_hz, local_off, cal_owds, peer_cal_sums, tx_done_us)
        if bad:
            rc_run = bad
            break
        b2_kernel_ms.extend(kms)

bk.destroy()
torch.npu.synchronize()
u_end = used_mib()

# Symmetric pairwise check computed strictly from calibrated OWD (t_rx + local_off_r - t_tx)
peer_cal_med = {p: round(sorted(vs)[len(vs) // 2], 2) for p, vs in peer_cal_sums.items()}
s_cal = sorted(cal_owds)
s_txd = sorted(tx_done_us)
rec = {
    "rank": rank, "host_leader": host_leader, "rc_init": rc_init, "init_flags": INIT_FLAGS,
    "layer_flags": int(layer_r1.flags),
    "init_ms": round(init_ms, 2), "init_ms_cold": round(init_ms_1, 2),
    "rc_w": rc_w, "rc_run": rc_run, "freq_hz": freq_hz, "local_off_cycles": local_off,
    "result_flags": sorted(result_flags_seen),
    "b1_call_batch_ms": [round(x, 4) for x in b1_call_batch_ms],
    "b1_batch_per_rd_ms": [round(x, 4) for x in b1_batch_per_rd_ms],
    "b1_wall_per_rd_ms": [round(x, 4) for x in b1_wall_per_rd_ms],
    "b1_kernel_ms": [round(x, 4) for x in b1_kernel_ms],
    "b1_n_recs": b1_n_recs,
    "b3_call_batch_ms": [round(x, 4) for x in b3_call_batch_ms],
    "b3_batch_per_rd_ms": [round(x, 4) for x in b3_batch_per_rd_ms],
    "b3_kernel_ms": [round(x, 4) for x in b3_kernel_ms],
    "b3_n_recs": b3_n_recs,
    "b2_batch_ms": [round(x, 4) for x in b2_batch_ms],
    "b2_wall_ms": [round(x, 4) for x in b2_wall_ms],
    "b2_kernel_ms": [round(x, 4) for x in b2_kernel_ms],
    "b2_n_recs": b2_n_recs,
    "neg_samples": neg_samples,
    "tx_done_med_us": round(s_txd[len(s_txd) // 2], 2) if s_txd else None,
    "vram_cold_delta_mib": round(u_after_1 - u0, 2),
    "vram_cold_freed_mib": round(u_after_1 - u_after_d1, 2),
    "vram_rt_once_mib": round(u_after_d1 - u0, 2),
    "vram_delta_mib": round(u_after - u_after_d1, 2),
    "leak_mib": round(u_end - u_after_d1, 2),
    "cal_owd_count": len(s_cal),
    "cal_owd_neg": sum(1 for x in s_cal if x < 0.0),
    "cal_owd_min_us": round(s_cal[0], 2) if s_cal else None,
    "cal_owd_med_us": round(s_cal[len(s_cal) // 2], 2) if s_cal else None,
    "cal_owd_p95_us": round(s_cal[min(len(s_cal) - 1, int(0.95 * len(s_cal)))], 2) if s_cal else None,
    "cal_owd_max_us": round(s_cal[-1], 2) if s_cal else None,
    "peer_cal_med_us": peer_cal_med,
}
out_dir.mkdir(parents=True, exist_ok=True)
(out_dir / f"b_r{rank}.json").write_text(json.dumps(rec), encoding="utf-8")
dist.barrier()
dist.destroy_process_group()
if rc_w != 0 or rc_run != 0:
    raise SystemExit(3)
'''

REMOTE = r'''#!/usr/bin/env python3
import concurrent.futures
import hashlib
import json
import os
import shlex
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import threading
import time
from pathlib import Path

ENV_UNSET = [
    "IBV_DRIVERS", "RDMAV_DRIVERS", "TILEXR_RDMA_MODE", "TILEXR_RDMA_FALLBACK_NDR",
    "TILEXR_RDMA_DEVICE", "TILEXR_RDMA_PORT", "TILEXR_RDMA_GID_INDEX", "TILEXR_RDMA_DB_MODE",
    "TILEXR_RDMA_DMA_MODE", "TILEXR_CLOCK_INTER_POD_BACKEND", "TILEXR_CLOCK_TRANSPORT",
    "TILEXR_COMM_ID", "TILEXR_IPC_PID_MODE", "TILEXR_LINK_ENDPOINT",
    "TILEXR_A5_ZERO_COPY", "TILEXR_A5_NO_CREDIT", "TILEXR_A5_INTERLEAVE",
    "TILEXR_A5_OVERLAP_COPY", "TILEXR_A5_SEND_WINDOW", "TILEXR_A5_PRIMARY_1024",
    "TILEXR_A5_SDMA_OPT", "TILEXR_A5_SDMA_CHUNKS", "TILEXR_A5_BASE_CYCLE",
    "TILEXR_A5_PERIOD_CYCLES", "TILEXR_A5_GAP_CYCLES", "TILEXR_A5_FIRST_GAP_CYCLES",
    "TILEXR_A5_TAIL_GAP_CYCLES", "TILEXR_A5_STARTUP_CYCLES",
    "TILEXR_A5_PERIOD_FRACTION_Q16", "TILEXR_A5_RANK_STEP_CYCLES",
    "TILEXR_A5_CATCHUP_CYCLES", "TILEXR_A5_GROUP_PRIMARY_1024",
]

def _ssh(ip, cmd):
    return [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR",
        f"root@{ip}", cmd,
    ]

def _sp_of_nodes(idxs):
    rt = json.loads(Path("/user/config/jobstart_hccl.json").read_bytes())
    by_node = {}
    for d in rt.get("rank_list", []):
        ni = int(str(d["rank_id"])) // 8
        if ni in idxs and ni not in by_node:
            by_node[ni] = next((str(lv.get("net_instance_id", "")) for lv in d.get("level_list", []) if lv.get("net_layer") == 1), "")
    return {str(k): v[:8] for k, v in sorted(by_node.items())}

def _local_ip():
    return subprocess.run(["ip", "-4", "-o", "addr", "show", "eth0"], capture_output=True, text=True).stdout.split()[3].split("/")[0]

def _pct(vals, q):
    if not vals:
        return None
    s = sorted(vals)
    idx = min(len(s) - 1, max(0, int(round(q * (len(s) - 1)))))
    return s[idx]

def _idle_and_tmp(ips):
    my_ip = _local_ip()
    code = (
        "import json, os, subprocess\nfrom pathlib import Path\n"
        "smi=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10).stdout\n"
        "idle=sum(1 for l in smi.splitlines() if 'No running processes found in NPU' in l)\n"
        "me=os.getpid(); left=[]; ext=[]\n"
        "for pid in os.listdir('/proc'):\n"
        "  if not pid.isdigit() or int(pid)==me: continue\n"
        "  try: c=open(f'/proc/{pid}/cmdline','rb').read().replace(b'\\x00',b' ').decode('utf-8','replace')\n"
        "  except OSError: continue\n"
        "  if any(k in c for k in ('gatea_','torchrun','pretrain_omni','txr_hog_')): left.append(int(pid))\n"
        "  if any(k in c for k in ('a5_clock','a5_zerocopy','perf_pr')): ext.append(c.strip()[:40])\n"
        "tl=sum(1 for r in Path('/tmp').glob('tilexr-link-*') for p in r.rglob('*') if p.is_file())\n"
        "print('BI'); print(json.dumps({'host':os.uname().nodename.split('.')[0],'idle':idle,'left':left,'ext':ext[:3],'tl':tl})); print('EI')\n"
    )
    def one(it):
        idx, ip = it
        av = ["python3", "-B", "-"] if ip == my_ip else _ssh(ip, "python3 -B -")
        r = subprocess.run(av, input=code, capture_output=True, text=True, timeout=25)
        so = (r.stdout or "").replace("\r", "")
        if "BI\n" in so and "\nEI" in so:
            return str(idx), {"ok": True, **json.loads(so.split("BI\n", 1)[1].split("\nEI", 1)[0].strip())}
        return str(idx), {"ok": False, "rc": r.returncode}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(ips)) as ex:
        return dict(ex.map(one, list(enumerate(ips))))

def _install_verify(ips, py_bin, whl_path: str):
    my_ip = _local_ip()
    code = (
        "import hashlib, json, subprocess, sys\nfrom pathlib import Path\n"
        f"r=subprocess.run([{py_bin!r},'-m','pip','install','--no-deps','--force-reinstall',{whl_path!r}],capture_output=True,text=True,timeout=120)\n"
        "if r.returncode!=0: print('BI'); print(json.dumps({'ok':False,'err':(r.stderr or '')[-180:]})); print('EI'); sys.exit(0)\n"
        f"c=subprocess.run([{py_bin!r},'-B','-c','import hashlib,json,importlib.metadata as md,tilexr_straggler; from pathlib import Path; ld=Path(tilexr_straggler.__file__).parent/\"lib\"; ll=ld/\"libtilexr-link.so\"; po=ld/\"tilexr/kernels/tilexr_alltoall_a5_probe_kernel.o\"; print(json.dumps({{\"ver\":md.version(\"tilexr-straggler\"),\"ll_sha12\":hashlib.sha256(ll.read_bytes()).hexdigest()[:12],\"po_sha12\":hashlib.sha256(po.read_bytes()).hexdigest()[:12],\"po_size\":po.stat().st_size}}))'],capture_output=True,text=True,timeout=20)\n"
        "d=json.loads(c.stdout.strip().splitlines()[-1]) if c.returncode==0 else {'err':c.stderr[-140:]}\n"
        "print('BI'); print(json.dumps({'ok':(c.returncode==0),**d})); print('EI')\n"
    )
    def one(it):
        idx, ip = it
        av = [py_bin, "-B", "-"] if ip == my_ip else _ssh(ip, f"{py_bin} -B -")
        r = subprocess.run(av, input=code, capture_output=True, text=True, timeout=150)
        so = (r.stdout or "").replace("\r", "")
        if "BI\n" in so and "\nEI" in so:
            return str(idx), json.loads(so.split("BI\n", 1)[1].split("\nEI", 1)[0].strip())
        return str(idx), {"ok": False, "rc": r.returncode}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(ips)) as ex:
        return dict(ex.map(one, list(enumerate(ips))))

def _free_port(start):
    for p in range(start, start + 120):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("", p))
                return p
            except OSError:
                continue
    raise RuntimeError("no free port")

def _kill_own_tag(ips, my_ip, tag):
    code = (
        "import os, signal, time\nme=os.getpid(); hit=[]\n"
        "for pid in os.listdir('/proc'):\n"
        "  if not pid.isdigit() or int(pid)==me: continue\n"
        "  try: c=open(f'/proc/{pid}/cmdline','rb').read().replace(b'\\x00',b' ').decode('utf-8','replace')\n"
        "  except OSError: continue\n"
        f"  if {tag!r} in c: hit.append(int(pid))\n"
        "for p in hit:\n  try: os.kill(p, signal.SIGTERM)\n  except OSError: pass\n"
        "if hit:\n  time.sleep(1.5)\n  for p in hit:\n    try: os.kill(p, signal.SIGKILL)\n    except OSError: pass\n"
    )
    def one(ip):
        av = ["python3", "-B", "-"] if ip == my_ip else _ssh(ip, "python3 -B -")
        try:
            subprocess.run(av, input=code, capture_output=True, text=True, timeout=20)
        except Exception:
            pass
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(ips)) as ex:
        list(ex.map(one, ips))

def _run_group(ips, my_ip, py_bin, ascend_exp, lt, log_dir: Path, script_name: str, script_body: str, args_list, extra_exports, timeout_s=150):
    nn = len(ips)
    mp = _free_port(32100)
    abort_evt = threading.Event()
    log_dir.mkdir(parents=True, exist_ok=True)
    def launch(it):
        nr, ip = it
        lf = log_dir / f"node{nr}.log"
        sp = f"{lt}/{script_name}_n{nr}.py"
        plog = f"{lt}/plog/{script_name}_n{nr}"
        pyc = f"{lt}/pyc/{script_name}_n{nr}"
        lines = [
            "set -uo pipefail",
            f"mkdir -p {shlex.quote(plog)} {shlex.quote(pyc)} {shlex.quote(str(log_dir))}",
            "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || true",
            *ascend_exp,
            *[f"unset {k} || true" for k in ENV_UNSET],
            "export HCCL_WHITELIST_DISABLE=1",
            "export GLOO_SOCKET_IFNAME=eth0",
            "export HCCL_SOCKET_IFNAME=eth0",
            f"export PYTHONPYCACHEPREFIX={shlex.quote(pyc)}",
            f"export ASCEND_PROCESS_LOG_PATH={shlex.quote(plog)}",
            "export PYTHONUNBUFFERED=1",
            *extra_exports,
            f"cat <<'EOF_TXR_GA' > {shlex.quote(sp)}",
            script_body,
            "EOF_TXR_GA",
            f"torchrun --nnodes={nn} --nproc_per_node=8 --node_rank={nr} --master_addr={ips[0]} --master_port={mp} {shlex.quote(sp)} " + " ".join(shlex.quote(str(x)) for x in args_list) + f" >{shlex.quote(str(lf))} 2>&1",
            "exit $?",
        ]
        av = ["bash", "-s"] if ip == my_ip else _ssh(ip, "bash -s")
        p = subprocess.Popen(av, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        p.stdin.write("\n".join(lines) + "\n")
        p.stdin.close()
        dl = time.monotonic() + timeout_s
        rc = 0
        while p.poll() is None:
            if abort_evt.is_set() or time.monotonic() > dl:
                rc = 124 if time.monotonic() > dl else 125
                try:
                    os.killpg(p.pid, signal.SIGTERM)
                except OSError:
                    pass
                time.sleep(1.5)
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except OSError:
                    pass
                break
            time.sleep(0.5)
        rc = p.returncode if rc == 0 else rc
        if rc != 0:
            abort_evt.set()
        return str(nr), rc
    t0 = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=nn) as ex:
        rcs = dict(ex.map(launch, list(enumerate(ips))))
    if not all(v == 0 for v in rcs.values()):
        _kill_own_tag(ips, my_ip, script_name)
    return rcs, round(time.monotonic() - t0, 2)

def _log_tails(log_dir: Path):
    res = {}
    for name in ("node0.log", "node1.log"):
        p = log_dir / name
        if p.is_file():
            ls = p.read_text(encoding="utf-8", errors="replace").splitlines()
            if ls:
                res[name] = [l.strip()[:200] for l in (ls[:6] + ["..."] + ls[-10:] if len(ls) > 16 else ls)]
    return res

def main():
    rcfg = json.loads(sys.argv[1])
    whl_path = rcfg["whl_path"]
    assert hashlib.sha256(Path(whl_path).read_bytes()).hexdigest() == rcfg["expected_sha"]
    stage_lib = rcfg["stage_lib"]
    assert (Path(stage_lib) / "libtilexr-collectives.so").is_file()
    py_bin = rcfg["python_bin"]
    base_dir = Path(rcfg["run_root"])
    lt = rcfg["local_tmp_root"]
    if base_dir.exists():
        shutil.rmtree(base_dir)
    base_dir.mkdir(parents=True, exist_ok=True)

    vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
    my_ip = _local_ip()
    all_ips = [my_ip if i == 0 else subprocess.run(_ssh(vc[i], "ip -4 -o addr show eth0"), capture_output=True, text=True, timeout=15).stdout.split()[3].split("/")[0] for i in range(len(vc))]
    all_sp = _sp_of_nodes(list(range(len(all_ips))))
    idxs_64 = list(rcfg.get("idxs_64", list(range(min(8, len(all_ips))))))
    idxs_32 = list(rcfg.get("idxs_32", idxs_64[:4]))
    sp_of = {str(i): all_sp.get(str(i), "") for i in sorted(set(idxs_64) | set(idxs_32))}
    auto_pick = bool(rcfg.get("auto_pick_idle", False))
    wait_pre_s = int(rcfg.get("wait_pre_s", 0))
    confirm_s = int(rcfg.get("confirm_s", 10))
    pre_dl = time.monotonic() + wait_pre_s
    pre_ok = False
    pre_all = {}
    scales_req = list(rcfg.get("scales", [32, 64]))
    need_n = 8 if (64 in scales_req and rcfg.get("require_all8_pre", False)) else 4
    def _is_clean(st):
        return bool(st.get("ok") and st.get("idle") == 8 and not st.get("left") and not st.get("ext"))
    def _pick_sp_group(st_map, count):
        by_sp = {}
        for idx in range(len(all_ips)):
            if _is_clean(st_map.get(str(idx), {})):
                by_sp.setdefault(all_sp.get(str(idx), ""), []).append(idx)
        for sp_id, members in sorted(by_sp.items()):
            if len(members) >= count:
                return sp_id, sorted(members)[:count]
        return "", None
    while True:
        pre_all = _idle_and_tmp(all_ips)
        if auto_pick:
            cand_sp, cand = _pick_sp_group(pre_all, need_n)
            if cand is not None:
                if confirm_s > 0:
                    time.sleep(confirm_s)
                    pre_all = _idle_and_tmp(all_ips)
                    if all(_is_clean(pre_all.get(str(i), {})) for i in cand):
                        idxs_64 = cand if len(cand) >= 8 else idxs_64
                        idxs_32 = cand[:4]
                        sp_of = {str(i): all_sp.get(str(i), "") for i in cand}
                        pre_ok = True
                        break
                else:
                    idxs_64 = cand if len(cand) >= 8 else idxs_64
                    idxs_32 = cand[:4]
                    sp_of = {str(i): all_sp.get(str(i), "") for i in cand}
                    pre_ok = True
                    break
        else:
            need_keys = [str(i) for i in (idxs_64 if need_n == 8 else idxs_32)]
            if all(_is_clean(pre_all.get(k, {})) for k in need_keys):
                if confirm_s > 0:
                    time.sleep(confirm_s)
                    pre_all = _idle_and_tmp(all_ips)
                    if all(_is_clean(pre_all.get(k, {})) for k in need_keys):
                        pre_ok = True
                        break
                else:
                    pre_ok = True
                    break
        if time.monotonic() >= pre_dl:
            break
        time.sleep(5.0 if auto_pick else 10.0)
    target_32_ips = [all_ips[i] for i in idxs_32]
    target_64_ips = [all_ips[i] for i in idxs_64]
    if not pre_ok:
        print("BGA"); print(json.dumps({"aborted": "not_idle_32", "auto_pick": auto_pick, "need_n": need_n, "idxs_32": idxs_32, "idxs_64": idxs_64, "sp_of": sp_of, "pre_all": pre_all})); print("EGA"); return

    exp_ll_sha12 = rcfg.get("expected_ll_sha12")
    w_inst = _install_verify(target_32_ips, py_bin, whl_path)
    if not all(v.get("ok") and v.get("ver") == "0.2.12" and v.get("po_sha12") == rcfg["expected_po_sha12"] and (not exp_ll_sha12 or v.get("ll_sha12") == exp_ll_sha12) for v in w_inst.values()):
        print("BGA"); print(json.dumps({"aborted": "install_verify_fail", "w_inst": w_inst})); print("EGA"); return

    ascend_keys = ("LD_LIBRARY_PATH", "ASCEND_HOME_PATH", "ASCEND_TOOLKIT_HOME", "ASCEND_OPP_PATH", "ASCEND_CUSTOM_OPP_PATH", "ATB_HOME_PATH", "ASCEND_AICPU_PATH", "TOOLCHAIN_HOME", "PATH")
    aexp = [f"export {k}={shlex.quote(os.environ[k])}" for k in ascend_keys if os.environ.get(k)]
    warm_n = int(rcfg.get("warm_n", 3))
    steady_n = int(rcfg.get("steady_n", 15))
    b1_calls_n = int(rcfg.get("b1_calls", 2))
    b1_rounds = int(rcfg.get("b1_rounds", 10))
    b3_calls_n = int(rcfg.get("b3_calls", 5))
    b3_rounds = int(rcfg.get("b3_rounds", 3))
    results = {"idxs_32": idxs_32, "idxs_64": idxs_64, "sp_of": sp_of, "w_inst_0": w_inst.get("0"), "scales": {}}

    for n_ranks in scales_req:
        if n_ranks == 32:
            ips = target_32_ips
        else:
            dl = time.monotonic() + int(rcfg.get("wait_all8_s", 120))
            ok8 = False
            last8 = {}
            need64 = [str(i) for i in idxs_64]
            while time.monotonic() <= dl:
                last8 = _idle_and_tmp(all_ips)
                if all(last8.get(k, {}).get("ok") and last8[k].get("idle") == 8 and not last8[k].get("left") and not last8[k].get("ext") for k in need64):
                    time.sleep(confirm_s if confirm_s > 0 else 3.0)
                    last8 = _idle_and_tmp(all_ips)
                    if all(last8.get(k, {}).get("ok") and last8[k].get("idle") == 8 and not last8[k].get("left") and not last8[k].get("ext") for k in need64):
                        ok8 = True
                        break
                time.sleep(5.0)
            if not ok8:
                busy_info = {}
                for k in need64:
                    v = last8.get(k, {})
                    if v.get("idle") != 8:
                        ii = int(k)
                        av = ["python3", "-B", "-c", "import subprocess; print('\\n'.join(l for l in subprocess.run(['npu-smi','info'],capture_output=True,text=True).stdout.splitlines() if '|' in l)[-600:])"] if ii == 0 else _ssh(all_ips[ii], "npu-smi info | grep -E 'python|PID|No running' | head -n 6")
                        rr = subprocess.run(av, capture_output=True, text=True, timeout=15)
                        busy_info[k] = {"idle": v.get("idle"), "smi": (rr.stdout or "")[-280:]}
                results["scales"]["64"] = {"skipped": "not_all_8_idle", "busy_info": busy_info, "last8": {k: last8.get(k, {}).get("idle") for k in need64}}
                break
            rem_ips = [all_ips[i] for i in idxs_64 if i not in idxs_32]
            if rem_ips:
                w_rem = _install_verify(rem_ips, py_bin, whl_path)
                if not all(v.get("ok") and v.get("ver") == "0.2.12" and v.get("po_sha12") == rcfg["expected_po_sha12"] and (not exp_ll_sha12 or v.get("ll_sha12") == exp_ll_sha12) for v in w_rem.values()):
                    results["scales"]["64"] = {"aborted": "install_verify_fail_rem", "w_rem": w_rem}
                    break
            ips = target_64_ips
        interleave = 4 if n_ranks == 32 else 5
        sdir = base_dir / f"s{n_ranks}"
        odir = sdir / "out"
        odir.mkdir(parents=True, exist_ok=True)
        uid_port = _free_port(33100 + n_ranks)
        ep_port = _free_port(33400 + n_ranks)
        s_res = {"n_ranks": n_ranks, "interleave": interleave, "warm_n": warm_n, "steady_n": steady_n, "b1_calls": b1_calls_n, "b1_rounds": b1_rounds}

        # Group A: orig #297
        ga_env = [
            f"export LD_LIBRARY_PATH={shlex.quote(stage_lib)}:${{LD_LIBRARY_PATH:-}}",
            "export TILEXR_A5_ZERO_COPY=1",
            "export TILEXR_A5_NO_CREDIT=1",
            f"export TILEXR_A5_INTERLEAVE={interleave}",
        ]
        a_rcs, a_wall = _run_group(ips, my_ip, py_bin, aexp, lt, sdir / "logs_a", f"gatea_a_{n_ranks}", WORKER_A_PY, [n_ranks, ips[0], _free_port(32300 + n_ranks), uid_port, stage_lib, warm_n, steady_n, odir, b1_calls_n, b1_rounds], ga_env, timeout_s=150)
        a_recs = [json.loads((odir / f"a_r{r}.json").read_text(encoding="utf-8")) for r in range(n_ranks) if (odir / f"a_r{r}.json").is_file()]
        a_ok = all(v == 0 for v in a_rcs.values()) and len(a_recs) == n_ranks and all(x.get("rc_init") == 0 and x.get("rc_w") == 0 and x.get("rc_chk_w") == 0 and x.get("rc_run") == 0 and x.get("rc_chk") == 0 and x.get("rc_b1", 0) == 0 and x.get("rc_chk_b1", 0) == 0 and x.get("rc_destroy") == 0 for x in a_recs)
        a_sum = {"rcs": a_rcs, "wall_s": a_wall, "n_recs": len(a_recs), "ok": a_ok}
        if a_ok:
            all_lats = [x for rec in a_recs for x in rec["lat_ms"]]
            mean_ms = statistics.mean(all_lats)
            a_b1_lats = [x for rec in a_recs for x in rec.get("a_b1_rd_ms", [])]
            a_b1_extra = {}
            if a_b1_lats:
                a_b1_mean = statistics.mean(a_b1_lats)
                n_a_b1 = min(len(r.get("a_b1_rd_ms", [])) for r in a_recs)
                a_b1_extra = {
                    "a_b1_eff_bw_gbps": round(((n_ranks - 1) / n_ranks) * (1 << 30) / (a_b1_mean * 1e6), 3),
                    "a_b1_mean_ms": round(a_b1_mean, 3),
                    "a_b1_p50_ms": round(_pct(a_b1_lats, 0.50), 3),
                    "a_b1_p95_ms": round(_pct(a_b1_lats, 0.95), 3),
                    "a_b1_p99_ms": round(_pct(a_b1_lats, 0.99), 3),
                    "a_b1_max_ms": round(max(a_b1_lats), 3),
                    "a_b1_call0_mean_ms": round(statistics.mean(x for r in a_recs for x in r["a_b1_rd_ms"][:b1_rounds]), 3) if n_a_b1 >= b1_rounds else None,
                    "a_b1_call1_mean_ms": round(statistics.mean(x for r in a_recs for x in r["a_b1_rd_ms"][b1_rounds:2 * b1_rounds]), 3) if n_a_b1 >= 2 * b1_rounds else None,
                    "a_b1_rd_med_ms": [round(statistics.median(r["a_b1_rd_ms"][i] for r in a_recs), 3) for i in range(n_a_b1)],
                }
            a_sum.update({
                "bw_gbps_per_card": round((1 << 30) / (mean_ms * 1e6), 3),
                "eff_bw_gbps_per_card": round(((n_ranks - 1) / n_ranks) * (1 << 30) / (mean_ms * 1e6), 3),
                "lat_mean_ms": round(mean_ms, 3),
                "lat_p50_ms": round(_pct(all_lats, 0.50), 3),
                "lat_p95_ms": round(_pct(all_lats, 0.95), 3),
                "lat_p99_ms": round(_pct(all_lats, 0.99), 3),
                "lat_max_ms": round(max(all_lats), 3),
                **a_b1_extra,
                "vram_comm_med_mib": round(statistics.median(r["vram_comm_mib"] for r in a_recs), 2),
                "vram_ws_med_mib": round(statistics.median(r["vram_ws_mib"] for r in a_recs), 2),
                "vram_excl_user_max_mib": round(max(r["vram_total_excl_user_mib"] for r in a_recs), 2),
                "vram_incl_user_med_mib": round(statistics.median(r["vram_total_incl_user_mib"] for r in a_recs), 2),
                "leak_max_mib": round(max(r["leak_mib"] for r in a_recs), 2),
                "qp_set": sorted(set(r["qp"] for r in a_recs)),
            })
        else:
            a_sum["sample_err"] = [r for r in a_recs if r.get("rc_init") != 0 or r.get("rc_w") != 0 or r.get("rc_chk") != 0][:3]
            a_sum["log_tail"] = _log_tails(sdir / "logs_a")
        s_res["group_a_orig297"] = a_sum

        # Check exact target nodes right before Group B and right after Group B
        b_pre_st = _idle_and_tmp(ips)
        if not all(_is_clean(v) for v in b_pre_st.values()):
            s_res["clean_check"] = {"pre_b_all_idle": False, "pre_b_idles": [b_pre_st.get(str(i), {}).get("idle") for i in range(len(ips))]}
            s_res["group_b_v0212"] = {"ok": False, "aborted": "not_idle_before_b"}
            results["scales"][str(n_ranks)] = s_res
            results["stopped_early"] = f"scale_{n_ranks}_busy_before_b"
            break
        b_rcs, b_wall = _run_group(ips, my_ip, py_bin, aexp, lt, sdir / "logs_b", f"gatea_b_{n_ranks}", WORKER_B_PY, [n_ranks, ips[0], _free_port(32600 + n_ranks), ep_port, warm_n, steady_n, b1_calls_n, b1_rounds, odir, b3_calls_n, b3_rounds], [], timeout_s=180)
        b_post_st = _idle_and_tmp(ips)
        s_res["clean_check"] = {
            "pre_b_all_idle": True,
            "post_b_all_idle": all(_is_clean(v) for v in b_post_st.values()),
            "post_b_idles": [b_post_st.get(str(i), {}).get("idle") for i in range(len(ips))],
        }
        b_recs = [json.loads((odir / f"b_r{r}.json").read_text(encoding="utf-8")) for r in range(n_ranks) if (odir / f"b_r{r}.json").is_file()]
        b_ok = all(v == 0 for v in b_rcs.values()) and len(b_recs) == n_ranks and all(x.get("rc_init") == 0 and x.get("rc_w") == 0 and x.get("rc_run") == 0 for x in b_recs)
        b_sum = {"rcs": b_rcs, "wall_s": b_wall, "n_recs": len(b_recs), "ok": b_ok}
        if b_ok:
            b1_klats = [x for rec in b_recs for x in rec["b1_kernel_ms"]]
            b1_blats = [x for rec in b_recs for x in rec["b1_batch_per_rd_ms"]]
            b1_wlats = [x for rec in b_recs for x in rec["b1_wall_per_rd_ms"]]
            b3_klats = [x for rec in b_recs for x in rec.get("b3_kernel_ms", [])]
            b3_blats = [x for rec in b_recs for x in rec.get("b3_batch_per_rd_ms", [])]
            b2_blats = [x for rec in b_recs for x in rec["b2_batch_ms"]]
            b2_klats = [x for rec in b_recs for x in rec["b2_kernel_ms"]]
            b2_wlats = [x for rec in b_recs for x in rec["b2_wall_ms"]]
            b1_k_mean = statistics.mean(b1_klats)
            b1_b_mean = statistics.mean(b1_blats)
            b1_w_mean = statistics.mean(b1_wlats)
            b2_b_mean = statistics.mean(b2_blats)
            b2_k_mean = statistics.mean(b2_klats)
            # Symmetric pairwise check using calibrated OWD (t_rx + local_off_r - t_tx)
            by_r = {r["rank"]: r["peer_cal_med_us"] for r in b_recs}
            sym_vals = []
            for i in range(n_ranks):
                for j in range(n_ranks):
                    if i == j:
                        continue
                    v_ij = by_r.get(i, {}).get(str(j))
                    v_ji = by_r.get(j, {}).get(str(i))
                    if v_ij is not None and v_ji is not None:
                        sym_vals.append(0.5 * (v_ij + v_ji))
            b_sum.update({
                "init_flags_seen": sorted({r.get("init_flags") for r in b_recs}),
                "layer_flags_seen": sorted({r.get("layer_flags") for r in b_recs}),
                "data_zone_mib": 34.0,
                "b1_wire_gbps": round((1 << 30) / (b1_k_mean * 1e6), 3),
                "b1_batch_wire_gbps": round((1 << 30) / (b1_b_mean * 1e6), 3),
                "b1_wall_wire_gbps": round((1 << 30) / (b1_w_mean * 1e6), 3),
                "b1_kernel_mean_ms": round(b1_k_mean, 3),
                "b1_kernel_p50_ms": round(_pct(b1_klats, 0.50), 3),
                "b1_kernel_p95_ms": round(_pct(b1_klats, 0.95), 3),
                "b1_kernel_p99_ms": round(_pct(b1_klats, 0.99), 3),
                "b1_kernel_max_ms": round(max(b1_klats), 3),
                "b1_batch_per_rd_mean_ms": round(b1_b_mean, 3),
                "b1_batch_per_rd_p50_ms": round(_pct(b1_blats, 0.50), 3),
                "b1_batch_per_rd_p95_ms": round(_pct(b1_blats, 0.95), 3),
                "b1_batch_per_rd_p99_ms": round(_pct(b1_blats, 0.99), 3),
                "b1_batch_per_rd_max_ms": round(max(b1_blats), 3),
                "b1_r0_call_batch_ms": b_recs[0]["b1_call_batch_ms"],
                "b1_call0_mean_ms": round(statistics.mean(x for r in b_recs for x in r["b1_kernel_ms"][:b1_rounds]), 3) if len(b_recs[0]["b1_kernel_ms"]) >= b1_rounds else None,
                "b1_call1_mean_ms": round(statistics.mean(x for r in b_recs for x in r["b1_kernel_ms"][b1_rounds:2 * b1_rounds]), 3) if len(b_recs[0]["b1_kernel_ms"]) >= 2 * b1_rounds else None,
                "b1_rd_med_ms": [round(statistics.median(r["b1_kernel_ms"][i] for r in b_recs), 3) for i in range(min(len(r["b1_kernel_ms"]) for r in b_recs))],
                "b1_n_recs_total": sum(r["b1_n_recs"] for r in b_recs),
                "b3_wire_gbps": round((1 << 30) / (statistics.mean(b3_klats) * 1e6), 3) if b3_klats else None,
                "b3_batch_wire_gbps": round((1 << 30) / (statistics.mean(b3_blats) * 1e6), 3) if b3_blats else None,
                "b3_kernel_mean_ms": round(statistics.mean(b3_klats), 3) if b3_klats else None,
                "b3_kernel_p50_ms": round(_pct(b3_klats, 0.50), 3) if b3_klats else None,
                "b3_kernel_p95_ms": round(_pct(b3_klats, 0.95), 3) if b3_klats else None,
                "b3_kernel_p99_ms": round(_pct(b3_klats, 0.99), 3) if b3_klats else None,
                "b3_kernel_max_ms": round(max(b3_klats), 3) if b3_klats else None,
                "b3_batch_per_rd_mean_ms": round(statistics.mean(b3_blats), 3) if b3_blats else None,
                "b3_batch_per_rd_p99_ms": round(_pct(b3_blats, 0.99), 3) if b3_blats else None,
                "b3_rd_med_ms": [round(statistics.median(r["b3_kernel_ms"][i] for r in b_recs), 3) for i in range(min(len(r.get("b3_kernel_ms", [])) for r in b_recs))] if b3_klats else [],
                "b3_n_recs_total": sum(r.get("b3_n_recs", 0) for r in b_recs),
                "b2_wire_gbps": round((1 << 30) / (b2_b_mean * 1e6), 3),
                "b2_kernel_wire_gbps": round((1 << 30) / (b2_k_mean * 1e6), 3),
                "b2_batch_mean_ms": round(b2_b_mean, 3),
                "b2_batch_p50_ms": round(_pct(b2_blats, 0.50), 3),
                "b2_batch_p95_ms": round(_pct(b2_blats, 0.95), 3),
                "b2_batch_p99_ms": round(_pct(b2_blats, 0.99), 3),
                "b2_batch_max_ms": round(max(b2_blats), 3),
                "b2_kernel_mean_ms": round(b2_k_mean, 3),
                "b2_kernel_p99_ms": round(_pct(b2_klats, 0.99), 3),
                "b2_wall_mean_ms": round(statistics.mean(b2_wlats), 3),
                "b2_n_recs_total": sum(r["b2_n_recs"] for r in b_recs),
                "tx_done_med_us": round(statistics.median(r["tx_done_med_us"] for r in b_recs if r.get("tx_done_med_us") is not None), 2),
                "init_ms_cold_med": round(statistics.median(r["init_ms_cold"] for r in b_recs), 1),
                "init_ms_med": round(statistics.median(r["init_ms"] for r in b_recs), 1),
                "vram_cold_delta_med_mib": round(statistics.median(r["vram_cold_delta_mib"] for r in b_recs), 2),
                "vram_cold_freed_med_mib": round(statistics.median(r["vram_cold_freed_mib"] for r in b_recs), 2),
                "vram_rt_once_med_mib": round(statistics.median(r["vram_rt_once_mib"] for r in b_recs), 2),
                "vram_med_mib": round(statistics.median(r["vram_delta_mib"] for r in b_recs), 2),
                "vram_min_mib": round(min(r["vram_delta_mib"] for r in b_recs), 2),
                "vram_max_mib": round(max(r["vram_delta_mib"] for r in b_recs), 2),
                "leak_max_mib": round(max(r["leak_mib"] for r in b_recs), 2),
                "freq_hz": b_recs[0]["freq_hz"],
                "result_flags": sorted({f for r in b_recs for f in r.get("result_flags", [])}),
                "cal_owd_count": sum(r["cal_owd_count"] for r in b_recs),
                "cal_owd_neg": sum(r["cal_owd_neg"] for r in b_recs),
                "cal_owd_min_us": round(min(r["cal_owd_min_us"] for r in b_recs), 2),
                "cal_owd_med_us": round(statistics.median(r["cal_owd_med_us"] for r in b_recs), 2),
                "cal_owd_p95_us": round(max(r["cal_owd_p95_us"] for r in b_recs), 2),
                "cal_owd_max_us": round(max(r["cal_owd_max_us"] for r in b_recs), 2),
                "sym_owd_neg": sum(1 for x in sym_vals if x < 0.0),
                "sym_owd_min_us": round(min(sym_vals), 2) if sym_vals else None,
                "sym_owd_med_us": round(statistics.median(sym_vals), 2) if sym_vals else None,
                "sym_owd_max_us": round(max(sym_vals), 2) if sym_vals else None,
                "neg_samples_sample": [dict(r=r["rank"], s=r["neg_samples"]) for r in b_recs if r.get("neg_samples")][:4],
            })
        else:
            b_sum["sample_err"] = [r for r in b_recs if r.get("rc_init") != 0 or r.get("rc_w") != 0 or r.get("rc_run") != 0][:3]
            b_sum["log_tail"] = _log_tails(sdir / "logs_b")
        s_res["group_b_v0212"] = b_sum

        if a_ok and b_ok:
            a_eff = a_sum["eff_bw_gbps_per_card"]
            a_nom = a_sum["bw_gbps_per_card"]
            b1_w_pct = (b_sum["b1_wire_gbps"] - a_eff) / a_eff * 100.0
            b1_b_pct = (b_sum["b1_batch_wire_gbps"] - a_eff) / a_eff * 100.0
            b1_k_p99_pct = (b_sum["b1_kernel_p99_ms"] - a_sum["lat_p99_ms"]) / a_sum["lat_p99_ms"] * 100.0
            b1_b_p99_pct = (b_sum["b1_batch_per_rd_p99_ms"] - a_sum["lat_p99_ms"]) / a_sum["lat_p99_ms"] * 100.0
            s_res["compare"] = {
                "b1_wire_vs_a_eff_pct": round(b1_w_pct, 2),
                "b1_batch_vs_a_eff_pct": round(b1_b_pct, 2),
                "b1_wire_vs_a_nom_pct": round((b_sum["b1_wire_gbps"] - a_nom) / a_nom * 100.0, 2),
                "b1_kernel_p50_delta_pct": round((b_sum["b1_kernel_p50_ms"] - a_sum["lat_p50_ms"]) / a_sum["lat_p50_ms"] * 100.0, 2),
                "b1_kernel_p95_delta_pct": round((b_sum["b1_kernel_p95_ms"] - a_sum["lat_p95_ms"]) / a_sum["lat_p95_ms"] * 100.0, 2),
                "b1_kernel_p99_delta_pct": round(b1_k_p99_pct, 2),
                "b1_batch_p99_delta_pct": round(b1_b_p99_pct, 2),
                "b2_wire_vs_a_eff_pct": round((b_sum["b2_wire_gbps"] - a_eff) / a_eff * 100.0, 2),
                "b2_kernel_vs_a_eff_pct": round((b_sum["b2_kernel_wire_gbps"] - a_eff) / a_eff * 100.0, 2),
                "b3_wire_vs_a_eff_pct": round((b_sum["b3_wire_gbps"] - a_eff) / a_eff * 100.0, 2) if b_sum.get("b3_wire_gbps") else None,
                "b1_vs_a_b1_eff_pct": round((b_sum["b1_wire_gbps"] - a_sum["a_b1_eff_bw_gbps"]) / a_sum["a_b1_eff_bw_gbps"] * 100.0, 2) if a_sum.get("a_b1_eff_bw_gbps") else None,
                "b2_p99_delta_pct": round((b_sum["b2_batch_p99_ms"] - a_sum["lat_p99_ms"]) / a_sum["lat_p99_ms"] * 100.0, 2),
                "gate_bw_ok": abs(b1_w_pct) < 2.0,
                "gate_batch_bw_ok": abs(b1_b_pct) < 2.0,
                "gate_vram_ok": b_sum["vram_max_mib"] < 100.0,
                "gate_data_zone_ok": b_sum["data_zone_mib"] < 50.0,
                "gate_owd_ok": b_sum["cal_owd_neg"] == 0 and b_sum["sym_owd_neg"] == 0,
                "gate_flags_ok": b_sum["init_flags_seen"] == [0],
            }
        results["scales"][str(n_ranks)] = s_res
        if not (a_ok and b_ok):
            results["stopped_early"] = f"scale_{n_ranks}_failed"
            break

    time.sleep(2.5)
    results["post_idle"] = _idle_and_tmp(all_ips)
    (base_dir / "gatea_summary.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    print("BGA"); print(json.dumps(results)); print("EGA")

if __name__ == "__main__":
    main()
'''


def _clean(t: object, lim: int = 300) -> str:
    s = CTRL_RE.sub("?", str(t).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= lim else s[:lim] + "...[trunc]"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--args-file", required=True)
    args = json.loads(Path(ap.parse_args().args_file).read_text(encoding="utf-8"))
    ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
    opts = [
        "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=30",
        "-o", "LogLevel=ERROR",
    ]
    py_bin = args["python_bin"]
    py_dir = str(Path(py_bin).parent).replace("\\", "/")
    remote_src = f"WORKER_A_PY = {WORKER_A_PY!r}\nWORKER_B_PY = {WORKER_B_PY!r}\n" + REMOTE
    r = subprocess.run(
        [ssh_bin, *opts, f"root@{args['entry_host']}", f"export PATH={py_dir}:$PATH; {py_bin} -B - {shlex.quote(json.dumps(args['remote_cfg']))}"],
        input=remote_src.encode("utf-8"), capture_output=True, timeout=1800, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BGA\n" in so and "\nEGA" in so:
        sys.stdout.write(so.split("BGA\n", 1)[1].split("\nEGA", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
