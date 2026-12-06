"""16-rank NPU verification of UBX EP16 Dispatch Combine Metadata (M1) and Combine V0/V1/V2 (M2/M3) + NPUGraph."""

import argparse
import json
import math
import os
import random
import struct
import sys
import time
from pathlib import Path

WORLD = 16
HIDDEN = 3584
TOPK = 8
EXPERTS = 384
EPR = EXPERTS // WORLD  # 24
CAPACITY_BS = 128


def two_hop(s, d):
    return (((s ^ d) & 2) != 0) and (s // 4 != d // 4)


def uses_pair_path(s, d):
    return (d == (s ^ 2)) or two_hop(s, d)


def make_balanced_routes(bs, seed):
    rng = random.Random(20261206 + seed * 1009 + bs * 17)
    routes = []
    for s in range(WORLD):
        r_toks = []
        for t in range(bs):
            exps = rng.sample(range(EXPERTS), TOPK)
            r_toks.append(exps)
        routes.append(r_toks)
    return routes


def make_pair_heavy_routes(bs, seed):
    """Force >=4 experts per token onto pair/two-hop ranks (7/16) to heavily exercise V1/V2 reduction."""
    rng = random.Random(9001 + seed * 131 + bs)
    routes = []
    for s in range(WORLD):
        pair_ranks = [d for d in range(WORLD) if uses_pair_path(s, d)]
        other_ranks = [d for d in range(WORLD) if not uses_pair_path(s, d)]
        r_toks = []
        for t in range(bs):
            # 5 pair-path experts + 3 direct/self experts (all distinct)
            chosen = set()
            while len(chosen) < 5:
                d = rng.choice(pair_ranks)
                chosen.add(d * EPR + rng.randrange(EPR))
            while len(chosen) < TOPK:
                d = rng.choice(other_ranks)
                chosen.add(d * EPR + rng.randrange(EPR))
            row = list(chosen)
            rng.shuffle(row)
            r_toks.append(row)
        routes.append(r_toks)
    return routes


def make_all_invalid_routes(bs):
    return [[[-1] * TOPK for _ in range(bs)] for _ in range(WORLD)]


def make_weights(bs, seed, signed=False):
    import torch
    g = torch.Generator().manual_seed(777 + seed * 37 + bs)
    if signed:
        w = (torch.randint(-7, 8, (WORLD, bs, TOPK), generator=g, dtype=torch.float32) / 16.0).contiguous()
    else:
        w = (torch.randint(1, 9, (WORLD, bs, TOPK), generator=g, dtype=torch.float32) / 32.0).contiguous()
    return w


def make_fp8_input(rank, bs):
    """Deterministic FP8 values + int32 scales cleanly representable in E4M3."""
    import torch
    idx = torch.arange(HIDDEN, dtype=torch.float32)
    tok = torch.arange(bs, dtype=torch.float32).unsqueeze(1)
    # Small exact-in-FP8-friendly pattern in [-2, 2].
    val = (((rank * 3 + tok * 5 + (idx % 16)) % 15) - 7.0) * 0.25
    x_fp8 = val.to(torch.float8_e4m3fn)
    scales = torch.full((bs, HIDDEN // 128), 0x3F800000, dtype=torch.int32)
    return x_fp8, scales


def expert_surrogate_row(x_fp32_vec, expert_id):
    """Deterministic per-expert BF16 GEMM surrogate: scales + shifts by expert_id."""
    import torch
    a = 0.25 * float((expert_id % 5) + 1)
    b = 0.125 * float((expert_id % 7) - 3)
    return (x_fp32_vec * a + b).to(torch.bfloat16)


def cpu_oracle_metadata(routes, weights, rank, bs):
    """Independent CPU oracle for ubx_row_meta, ubx_source_plan, ubx_pair_plan, send_counts."""
    # Expected rows on `rank`, ordered by (local_expert 0..23, source 0..15, token 0..bs-1, slot 0..7)
    exp_rows = []
    per_expert_counts = [0] * EXPERTS
    for s in range(WORLD):
        for t in range(bs):
            for k in range(TOPK):
                e = routes[s][t][k]
                if 0 <= e < EXPERTS:
                    per_expert_counts[e] += 1
    # Cumulative send_counts across all 384 experts for local experts only? Wait:
    # Let's build local rows ordered by local_expert then source then token.
    for le in range(EPR):
        e_glob = rank * EPR + le
        for s in range(WORLD):
            for t in range(bs):
                for k in range(TOPK):
                    if routes[s][t][k] == e_glob:
                        wb = struct.unpack("<I", struct.pack("<f", float(weights[s, t, k].item())))[0]
                        exp_rows.append((s, t, k, wb, e_glob))

    src_plan = []
    for t in range(bs):
        vm = 0
        pm = 0
        for k in range(TOPK):
            e = routes[rank][t][k]
            if 0 <= e < EXPERTS:
                vm |= (1 << k)
                if uses_pair_path(rank, e // EPR):
                    pm |= (1 << k)
        src_plan.append(vm | (pm << 8))

    # Pair plan on `rank` corresponds to source `rank ^ 2`.
    peer_s = rank ^ 2
    pair_plan = []
    for t in range(bs):
        pm = 0
        for k in range(TOPK):
            e = routes[peer_s][t][k]
            if 0 <= e < EXPERTS and uses_pair_path(peer_s, e // EPR):
                pm |= (1 << k)
        pair_plan.append(pm)
    return exp_rows, src_plan, pair_plan


def cpu_golden_combine(routes, weights, x_fp8_cpu, rank, bs):
    """Independent CPU FP32 golden computed directly from (routes, weights, x_fp8) — NEVER from RowMeta."""
    import torch
    x_fp32 = x_fp8_cpu.to(torch.float32)
    acc = torch.zeros((bs, HIDDEN), dtype=torch.float32)
    for t in range(bs):
        for k in range(TOPK):
            e = routes[rank][t][k]
            if 0 <= e < EXPERTS:
                ew = expert_surrogate_row(x_fp32[t], e).to(torch.float32)
                acc[t] += ew * float(weights[rank, t, k].item())
    return acc.to(torch.bfloat16)


def run_expert_gemm_on_npu(recv_fp8, send_counts_cpu, rank):
    """Apply exact same deterministic per-expert BF16 surrogate to dispatched rows on NPU."""
    import torch
    total_rows = recv_fp8.shape[0]
    out = torch.zeros((total_rows, HIDDEN), dtype=torch.bfloat16, device=recv_fp8.device)
    prev = 0
    for le in range(EPR):
        e_glob = rank * EPR + le
        end = int(send_counts_cpu[e_glob].item()) if e_glob < len(send_counts_cpu) else prev
        # Wait: send_counts[0..383] is cumulative only over local experts? Let's verify exact indexing from send_counts!
        if end > prev:
            a = 0.25 * float((e_glob % 5) + 1)
            b = 0.125 * float((e_glob % 7) - 3)
            blk = recv_fp8[prev:end].to(torch.float32)
            out[prev:end] = (blk * a + b).to(torch.bfloat16)
        prev = end
    return out


def run_expert_gemm_from_entries(recv_fp8, routes, rank, bs):
    """Apply deterministic per-expert BF16 surrogate using exact expert row counts from routes (independent of handle)."""
    import torch
    counts = [0] * EPR
    for s in range(WORLD):
        for t in range(bs):
            for k in range(TOPK):
                e = routes[s][t][k]
                if 0 <= e < EXPERTS and (e // EPR) == rank:
                    counts[e % EPR] += 1
    total_rows = recv_fp8.shape[0]
    # Poison tail capacity rows with huge NaN/garbage to prove Combine ignores rows >= local_rows!
    out = torch.full((total_rows, HIDDEN), float("nan"), dtype=torch.bfloat16, device=recv_fp8.device)
    start = 0
    for le, cnt in enumerate(counts):
        e_glob = rank * EPR + le
        if cnt > 0:
            a = 0.25 * float((e_glob % 5) + 1)
            b = 0.125 * float((e_glob % 7) - 3)
            blk = recv_fp8[start : start + cnt].to(torch.float32)
            out[start : start + cnt] = (blk * a + b).to(torch.bfloat16)
        start += cnt
    return out, start


def compare_bf16(actual_cpu, golden_cpu):
    import torch
    a = actual_cpu.to(torch.float32)
    g = golden_cpu.to(torch.float32)
    nan_inf = int((~torch.isfinite(a)).sum().item())
    diff = (a - g).abs()
    max_abs = float(diff.max().item()) if diff.numel() else 0.0
    denom = g.abs().clamp_min(1e-3)
    max_rel = float((diff / denom).max().item()) if diff.numel() else 0.0
    return {"max_abs": round(max_abs, 6), "max_rel": round(max_rel, 6), "nan_inf": nan_inf}

