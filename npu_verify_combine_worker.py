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


def worker(rank, args):
    import torch
    import torch_npu  # noqa: F401
    import deep_ep
    from deep_ep._store import StoreGroup
    from deep_ep._runtime import runtime_of

    torch.npu.set_device(rank)
    torch.set_num_threads(1)
    os.environ["RANK"] = str(rank)
    os.environ["WORLD_SIZE"] = str(WORLD)
    os.environ["MASTER_ADDR"] = args.master_addr
    os.environ["MASTER_PORT"] = str(args.master_port)
    os.environ["DEEPEP_SHMEM_ENDPOINT"] = args.shmem_endpoint
    os.environ["DEEPEP_LL_BACKEND"] = "rdma"

    control = StoreGroup.from_env(timeout=120, standalone=True, namespace="ubx_combine_verify")
    buf = None
    results = {"rank": rank, "m1": {}, "m23": {}, "edges": {}, "graph": {}, "errors": []}

    def barrier(tag):
        control.barrier(tag)

    try:
        buf = deep_ep.ElasticBuffer(
            group=control,
            num_bytes=8 << 30,
            num_max_tokens_per_rank=CAPACITY_BS,
            hidden=0,
            num_topk=0,
            explicitly_destroy=True,
            num_cpu_timeout_secs=120,
            use_1g_huge_pages=False,
        )
        runtime = runtime_of(buf)

        def do_dispatch(routes, weights, bs, do_cpu_sync=False, meta_en="1"):
            os.environ["DEEPEP_UBX_EP16_COMBINE_META"] = meta_en
            x_fp8_cpu, sc_cpu = make_fp8_input(rank, bs)
            x_npu = (x_fp8_cpu.npu(), sc_cpu.npu())
            idx_npu = torch.tensor(routes[rank], dtype=torch.int64, device=f"npu:{rank}")
            w_npu = weights[rank].contiguous().npu()
            recv, _, _, handle, ev = buf.dispatch(
                x_npu,
                topk_idx=idx_npu,
                topk_weights=w_npu,
                num_experts=EXPERTS,
                num_max_tokens_per_rank=CAPACITY_BS,
                do_expand=True,
                do_cpu_sync=do_cpu_sync,
                do_handle_copy=True,
            )
            ev.current_stream_wait()
            torch.npu.synchronize()
            return recv, handle, x_fp8_cpu

        # ------------------------------------------------------------------
        # 1. M1 Metadata Oracle Check (BS=32, 64, 128 do_cpu_sync=False + BS=32 True)
        # ------------------------------------------------------------------
        for bs, sync in [(32, False), (64, False), (128, False), (32, True)]:
            tag = f"bs{bs}_sync{int(sync)}"
            routes = make_balanced_routes(bs, seed=10 + bs)
            weights = make_weights(bs, seed=10 + bs, signed=False)
            barrier(f"m1_pre_{tag}")
            recv, handle, _ = do_dispatch(routes, weights, bs, do_cpu_sync=sync, meta_en="1")

            exp_rows, exp_src_plan, exp_pair_plan = cpu_oracle_metadata(routes, weights, rank, bs)
            local_rows = int(handle.send_counts[-1].item())
            assert getattr(handle, "ubx_combine_meta_version", 0) == 1, "missing meta version"
            assert local_rows == len(exp_rows), f"rank {rank} {tag}: local_rows {local_rows} != {len(exp_rows)}"

            row_meta = handle.ubx_row_meta[:local_rows].cpu().tolist()
            # Match rows as set within each local expert? Even better: verify exact sorted order (e, src, tok, k)
            # Note: within (local_expert, source), tokens are written in slot order.
            got_rows = []
            for r in row_meta:
                # Reinterpret int32 as uint32
                u = [x & 0xFFFFFFFF for x in r]
                assert u[5] == 0 and u[6] == 0 and u[7] == 0, f"reserved non-zero: {u}"
                got_rows.append((u[0], u[1], u[2], u[3], u[4]))
            # Order check: must be grouped by expert_id ascending, then source_rank ascending, then token ascending.
            assert got_rows == exp_rows, (
                f"rank {rank} {tag}: row_meta mismatch (first diff: "
                f"{next(((i, a, b) for i, (a, b) in enumerate(zip(got_rows, exp_rows)) if a != b), None)})"
            )

            got_sp = [x & 0xFFFFFFFF for x in handle.ubx_source_plan.cpu().tolist()]
            assert got_sp == exp_src_plan, f"rank {rank} {tag}: source_plan mismatch"
            got_pp = [int(x) for x in handle.ubx_pair_plan.cpu().tolist()]
            assert got_pp == exp_pair_plan, f"rank {rank} {tag}: pair_plan mismatch"
            results["m1"][tag] = {"pass": True, "rows": local_rows}

        # ------------------------------------------------------------------
        # 2. M2/M3 Combine Correctness: V0, V1, V2 across BS=32, 64, 128 (do_cpu_sync=False)
        #    Note: tail capacity rows are poisoned with NaN to prove device-side send_counts[-1] gating!
        # ------------------------------------------------------------------
        for bs in (32, 64, 128):
            routes = make_balanced_routes(bs, seed=100 + bs)
            weights = make_weights(bs, seed=100 + bs, signed=False)
            barrier(f"m23_disp_bs{bs}")
            recv, handle, x_fp8_cpu = do_dispatch(routes, weights, bs, do_cpu_sync=False, meta_en="1")
            expert_out, local_rows = run_expert_gemm_from_entries(recv[0], routes, rank, bs)
            assert local_rows == int(handle.send_counts[-1].item())
            golden = cpu_golden_combine(routes, weights, x_fp8_cpu, rank, bs)

            for mode in ("v0", "v1", "v2"):
                os.environ["DEEPEP_UBX_EP16_COMBINE_MODE"] = mode
                barrier(f"m23_comb_{mode}_bs{bs}")
                out, rw, ev = buf.combine(expert_out, handle, topk_weights=None)
                ev.current_stream_wait()
                torch.npu.synchronize()
                assert rw is None and tuple(out.shape) == (bs, HIDDEN) and out.dtype == torch.bfloat16
                stats = compare_bf16(out.cpu(), golden)
                # V0 & V1 both accumulate in FP32 and cast to BF16 -> tiny FP32 addition order diff <= 1 ULP BF16.
                # V2 casts partial to BF16 mid-way -> slightly larger tolerance (still tight).
                tol_abs = 0.03125 if mode in ("v0", "v1") else 0.0625
                tol_rel = 0.01 if mode in ("v0", "v1") else 0.025
                ok = stats["nan_inf"] == 0 and (stats["max_abs"] <= tol_abs or stats["max_rel"] <= tol_rel)
                stats["pass"] = ok
                results["m23"][f"{mode}_bs{bs}"] = stats
                if not ok:
                    results["errors"].append(f"m23_{mode}_bs{bs}:{stats}")

        # ------------------------------------------------------------------
        # 3. Edge Cases (BS=32): all-invalid, pair-heavy+signed, repeat-handle, 6 consecutive banks, cpu_sync=True
        # ------------------------------------------------------------------
        # 3a. All-invalid (expert_id = -1) -> exact zero output!
        routes_inv = make_all_invalid_routes(32)
        weights_inv = make_weights(32, seed=201, signed=False)
        barrier("edge_inv_disp")
        recv, handle, _ = do_dispatch(routes_inv, weights_inv, 32, do_cpu_sync=False, meta_en="1")
        assert int(handle.send_counts[-1].item()) == 0
        # Entire expert_out poisoned with NaN -> must NOT be read!
        expert_nan = torch.full((recv[0].shape[0], HIDDEN), float("nan"), dtype=torch.bfloat16, device=f"npu:{rank}")
        for mode in ("v0", "v1", "v2"):
            os.environ["DEEPEP_UBX_EP16_COMBINE_MODE"] = mode
            barrier(f"edge_inv_{mode}")
            out, _, ev = buf.combine(expert_nan, handle, topk_weights=None)
            ev.current_stream_wait()
            torch.npu.synchronize()
            stats = compare_bf16(out.cpu(), torch.zeros((32, HIDDEN), dtype=torch.bfloat16))
            ok = stats["nan_inf"] == 0 and stats["max_abs"] == 0.0
            stats["pass"] = ok
            results["edges"][f"all_invalid_{mode}"] = stats
            if not ok:
                results["errors"].append(f"edge_all_invalid_{mode}:{stats}")

        # 3b. Pair-heavy (>=5 pair-path experts/token) + negative/cancelling weights
        routes_ph = make_pair_heavy_routes(32, seed=202)
        weights_ph = make_weights(32, seed=202, signed=True)
        barrier("edge_ph_disp")
        recv, handle, x_fp8_cpu = do_dispatch(routes_ph, weights_ph, 32, do_cpu_sync=False, meta_en="1")
        expert_out, _ = run_expert_gemm_from_entries(recv[0], routes_ph, rank, 32)
        golden_ph = cpu_golden_combine(routes_ph, weights_ph, x_fp8_cpu, rank, 32)
        for mode in ("v0", "v1", "v2"):
            os.environ["DEEPEP_UBX_EP16_COMBINE_MODE"] = mode
            barrier(f"edge_ph_{mode}")
            out, _, ev = buf.combine(expert_out, handle, topk_weights=None)
            ev.current_stream_wait()
            torch.npu.synchronize()
            stats = compare_bf16(out.cpu(), golden_ph)
            tol_abs = 0.03125 if mode in ("v0", "v1") else 0.0625
            ok = stats["nan_inf"] == 0 and (stats["max_abs"] <= tol_abs or stats["max_rel"] <= 0.025)
            stats["pass"] = ok
            results["edges"][f"pair_heavy_signed_{mode}"] = stats
            if not ok:
                results["errors"].append(f"edge_ph_{mode}:{stats}")

        # 3c. Repeat Combine twice on the exact same handle (bank alternation + handle immutability)
        os.environ["DEEPEP_UBX_EP16_COMBINE_MODE"] = "v1"
        barrier("edge_repeat_1")
        out1, _, ev1 = buf.combine(expert_out, handle, topk_weights=None)
        ev1.current_stream_wait()
        torch.npu.synchronize()
        barrier("edge_repeat_2")
        out2, _, ev2 = buf.combine(expert_out, handle, topk_weights=None)
        ev2.current_stream_wait()
        torch.npu.synchronize()
        eq = bool(torch.equal(out1.cpu(), out2.cpu()))
        results["edges"]["repeat_handle_v1"] = {"pass": eq}
        if not eq:
            results["errors"].append("edge_repeat_handle_v1:mismatch")

        # 3d. 6 consecutive alternating-bank rounds (changing routes/weights every round)
        os.environ["DEEPEP_UBX_EP16_COMBINE_MODE"] = "v1"
        six_max = 0.0
        six_ok = True
        for r_idx in range(6):
            routes_r = make_balanced_routes(32, seed=300 + r_idx)
            weights_r = make_weights(32, seed=300 + r_idx, signed=(r_idx % 2 == 1))
            barrier(f"edge_6r_d_{r_idx}")
            recv_r, h_r, x_r = do_dispatch(routes_r, weights_r, 32, do_cpu_sync=False, meta_en="1")
            eo_r, _ = run_expert_gemm_from_entries(recv_r[0], routes_r, rank, 32)
            g_r = cpu_golden_combine(routes_r, weights_r, x_r, rank, 32)
            barrier(f"edge_6r_c_{r_idx}")
            o_r, _, ev_r = buf.combine(eo_r, h_r, topk_weights=None)
            ev_r.current_stream_wait()
            torch.npu.synchronize()
            st = compare_bf16(o_r.cpu(), g_r)
            six_max = max(six_max, st["max_abs"])
            if st["nan_inf"] != 0 or st["max_abs"] > 0.03125:
                six_ok = False
        results["edges"]["six_consecutive_v1"] = {"pass": six_ok, "max_abs": round(six_max, 6)}
        if not six_ok:
            results["errors"].append(f"edge_six_consecutive_v1:{six_max}")

        # 3e. do_cpu_sync=True exact-row path at BS=32
        routes_s = make_balanced_routes(32, seed=401)
        weights_s = make_weights(32, seed=401, signed=False)
        barrier("edge_sync_d")
        recv_s, h_s, x_s = do_dispatch(routes_s, weights_s, 32, do_cpu_sync=True, meta_en="1")
        eo_s, lr_s = run_expert_gemm_from_entries(recv_s[0], routes_s, rank, 32)
        assert eo_s.shape[0] == lr_s
        g_s = cpu_golden_combine(routes_s, weights_s, x_s, rank, 32)
        os.environ["DEEPEP_UBX_EP16_COMBINE_MODE"] = "v1"
        barrier("edge_sync_c")
        o_s, _, ev_s = buf.combine(eo_s, h_s, topk_weights=None)
        ev_s.current_stream_wait()
        torch.npu.synchronize()
        st_s = compare_bf16(o_s.cpu(), g_s)
        ok_s = st_s["nan_inf"] == 0 and st_s["max_abs"] <= 0.03125
        st_s["pass"] = ok_s
        results["edges"]["cpu_sync_true_v1"] = st_s
        if not ok_s:
            results["errors"].append(f"edge_cpu_sync_true_v1:{st_s}")

        # ------------------------------------------------------------------
        # 4. ACL Graph (torch.npu.NPUGraph) Capture, Replay Correctness & Latency (BS=32, 64, 128)
        # ------------------------------------------------------------------
        ITERS = 20  # Even count -> exact bank 0/1 alternation inside captured graph
        REPLAYS = 3
        stream = runtime.stream
        for bs in (32, 64, 128):
            routes = make_balanced_routes(bs, seed=500 + bs)
            weights = make_weights(bs, seed=500 + bs, signed=False)
            x_fp8_cpu, sc_cpu = make_fp8_input(rank, bs)
            x_npu = (x_fp8_cpu.npu(), sc_cpu.npu())
            idx_npu = torch.tensor(routes[rank], dtype=torch.int64, device=f"npu:{rank}")
            w_npu = weights[rank].contiguous().npu()

            # 4a. Measure Dispatch D0 vs D1 in NPUGraph
            for meta_en, label in [("0", "disp_d0"), ("1", "disp_d1")]:
                os.environ["DEEPEP_UBX_EP16_COMBINE_META"] = meta_en
                barrier(f"g_{label}_warm_bs{bs}")
                for _ in range(4):
                    _, _, _, _, ev = buf.dispatch(
                        x_npu, topk_idx=idx_npu, topk_weights=w_npu,
                        num_experts=EXPERTS, num_max_tokens_per_rank=CAPACITY_BS,
                        do_expand=True, do_cpu_sync=False, do_handle_copy=True,
                    )
                    ev.current_stream_wait()
                torch.npu.synchronize()
                g = torch.npu.NPUGraph()
                kept = []
                with torch.npu.graph(g, stream=stream):
                    for _ in range(ITERS):
                        kept.append(buf.dispatch(
                            x_npu, topk_idx=idx_npu, topk_weights=w_npu,
                            num_experts=EXPERTS, num_max_tokens_per_rank=CAPACITY_BS,
                            do_expand=True, do_cpu_sync=False, do_handle_copy=True,
                        ))
                torch.npu.synchronize()
                # Warmup replay
                barrier(f"g_{label}_wrep_bs{bs}")
                with torch.npu.stream(stream):
                    g.replay()
                torch.npu.synchronize()
                times_us = []
                for rp in range(REPLAYS):
                    barrier(f"g_{label}_rep{rp}_bs{bs}")
                    e0 = torch.npu.Event(enable_timing=True)
                    e1 = torch.npu.Event(enable_timing=True)
                    with torch.npu.stream(stream):
                        e0.record(stream)
                        g.replay()
                        e1.record(stream)
                    torch.npu.synchronize()
                    times_us.append(e0.elapsed_time(e1) * 1000.0 / ITERS)
                results["graph"][f"{label}_bs{bs}"] = {"us": round(sorted(times_us)[len(times_us) // 2], 2)}
                del g, kept

            # Prepare fresh D1 handle & expert_out for Combine graph tests
            os.environ["DEEPEP_UBX_EP16_COMBINE_META"] = "1"
            barrier(f"g_prep_comb_bs{bs}")
            recv, handle, _ = do_dispatch(routes, weights, bs, do_cpu_sync=False, meta_en="1")
            expert_out, _ = run_expert_gemm_from_entries(recv[0], routes, rank, bs)
            golden = cpu_golden_combine(routes, weights, x_fp8_cpu, rank, bs)

            # 4b. Capture, replay-verify, and time Combine V0, V1, V2 in NPUGraph
            for mode in ("v0", "v1", "v2"):
                os.environ["DEEPEP_UBX_EP16_COMBINE_MODE"] = mode
                barrier(f"g_comb_{mode}_warm_bs{bs}")
                for _ in range(4):
                    _, _, ev = buf.combine(expert_out, handle, topk_weights=None)
                    ev.current_stream_wait()
                torch.npu.synchronize()

                g = torch.npu.NPUGraph()
                kept = []
                with torch.npu.graph(g, stream=stream):
                    for _ in range(ITERS):
                        kept.append(buf.combine(expert_out, handle, topk_weights=None))
                torch.npu.synchronize()

                # Zero last captured output tensor before replay to prove replay actually writes it!
                kept[-1][0].zero_()
                torch.npu.synchronize()
                barrier(f"g_comb_{mode}_wrep_bs{bs}")
                with torch.npu.stream(stream):
                    g.replay()
                torch.npu.synchronize()
                st_g = compare_bf16(kept[-1][0].cpu(), golden)
                tol_abs = 0.03125 if mode in ("v0", "v1") else 0.0625
                ok_g = st_g["nan_inf"] == 0 and (st_g["max_abs"] <= tol_abs or st_g["max_rel"] <= 0.025)
                if not ok_g:
                    results["errors"].append(f"graph_comb_{mode}_bs{bs}:{st_g}")

                times_us = []
                for rp in range(REPLAYS):
                    barrier(f"g_comb_{mode}_rep{rp}_bs{bs}")
                    e0 = torch.npu.Event(enable_timing=True)
                    e1 = torch.npu.Event(enable_timing=True)
                    with torch.npu.stream(stream):
                        e0.record(stream)
                        g.replay()
                        e1.record(stream)
                    torch.npu.synchronize()
                    times_us.append(e0.elapsed_time(e1) * 1000.0 / ITERS)
                results["graph"][f"comb_{mode}_bs{bs}"] = {
                    "pass": ok_g,
                    "us": round(sorted(times_us)[len(times_us) // 2], 2),
                    "max_abs": st_g["max_abs"],
                }
                del g, kept

        # Gather all 16 ranks' results to rank 0.
        all_ranks = control.all_gather(results, "gather_results")
        if rank == 0:
            all_errors = [f"r{r['rank']}:{e}" for r in all_ranks for e in r["errors"]]
            m1_ok = all(all(v["pass"] for v in r["m1"].values()) for r in all_ranks)
            m23_summary = {}
            for k in all_ranks[0]["m23"]:
                m23_summary[k] = {
                    "ok": all(r["m23"][k]["pass"] for r in all_ranks),
                    "max_abs": max(r["m23"][k]["max_abs"] for r in all_ranks),
                }
            edge_summary = {
                k: all(r["edges"][k]["pass"] for r in all_ranks)
                for k in all_ranks[0]["edges"]
            }
            graph_summary = {}
            for k in all_ranks[0]["graph"]:
                us_list = [r["graph"][k]["us"] for r in all_ranks]
                entry = {"max_us": round(max(us_list), 2), "med_us": round(sorted(us_list)[WORLD // 2], 2)}
                if "pass" in all_ranks[0]["graph"][k]:
                    entry["ok"] = all(r["graph"][k]["pass"] for r in all_ranks)
                graph_summary[k] = entry

            all_pass = (
                not all_errors
                and m1_ok
                and all(v["ok"] for v in m23_summary.values())
                and all(edge_summary.values())
                and all(v.get("ok", True) for v in graph_summary.values())
            )
            payload = {
                "all_pass": all_pass,
                "errors": all_errors[:20],
                "compact": {
                    "m1_ok": m1_ok,
                    "m23": m23_summary,
                    "edges": edge_summary,
                    "graph": graph_summary,
                },
                "ranks": all_ranks,
            }
            Path(args.out).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
            print(json.dumps({"all_pass": all_pass, "errors": all_errors[:5]}), flush=True)
        barrier("done")
    except Exception as exc:
        control.abort(exc)
        raise
    finally:
        if buf is not None:
            try:
                buf.destroy()
            except Exception:
                pass
        try:
            control.close()
        except Exception:
            pass


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--out", required=True)
    p.add_argument("--master-addr", default="127.0.0.1")
    p.add_argument("--master-port", type=int, default=29541)
    p.add_argument("--shmem-endpoint", default="127.0.0.1:29542")
    args = p.parse_args()
    import torch.multiprocessing as mp
    mp.spawn(worker, args=(args,), nprocs=WORLD, join=True)


if __name__ == "__main__":
    main()
