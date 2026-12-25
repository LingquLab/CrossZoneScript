#!/usr/bin/env python3
"""Offline r3 256P replay Part 2: Table 3 ground-truth stragglers, recall, and anomaly ablation."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import ctypes
from ctypes import wintypes
import heapq
import json
import math
from pathlib import Path
import re
import struct
import sys
import time
import warnings

warnings.simplefilter("ignore")

_SHARD_REC = struct.Struct("<HBBHhBIIHqqqI")
_REC_SIZE = _SHARD_REC.size  # 47 B
_IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")

CONFIGS = [(kf, oe) for kf in (4, 8) for oe in (4, 5, 6, 8)]
T_LIST_MS = (2, 5, 10)
T_LIST_NS = tuple(t * 1_000_000 for t in T_LIST_MS)
MIN_NS_PRIMARY = 1_000_000   # 1 ms
MIN_NS_SENS = 200_000        # 200 us
MARKER_NOISE_NS = 10_000     # 10 us
MIN_ROUNDS = 5
PERSIST_FRAC = 0.8


class _PMC(ctypes.Structure):
    _fields_ = [
        ("cb", wintypes.DWORD),
        ("PageFaultCount", wintypes.DWORD),
        ("PeakWorkingSetSize", ctypes.c_size_t),
        ("WorkingSetSize", ctypes.c_size_t),
        ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPagedPoolUsage", ctypes.c_size_t),
        ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
        ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
        ("PagefileUsage", ctypes.c_size_t),
        ("PeakPagefileUsage", ctypes.c_size_t),
    ]


def _rss_mb() -> tuple[float, float]:
    if sys.platform != "win32":
        return 0.0, 0.0
    try:
        pmc = _PMC()
        pmc.cb = ctypes.sizeof(pmc)
        k32 = ctypes.windll.kernel32
        k32.GetCurrentProcess.restype = wintypes.HANDLE
        proc = k32.GetCurrentProcess()
        fn = getattr(k32, "K32GetProcessMemoryInfo", None) or ctypes.windll.psapi.GetProcessMemoryInfo
        fn.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]
        fn.restype = wintypes.BOOL
        if fn(proc, ctypes.byref(pmc), pmc.cb):
            return pmc.WorkingSetSize / (1024 * 1024), pmc.PeakWorkingSetSize / (1024 * 1024)
        return 0.0, 0.0
    except Exception:
        return 0.0, 0.0


def _redact(s: str) -> str:
    return _IP_RE.sub("<ip>", s)


def _median_sorted(s: list[int]) -> float:
    n = len(s)
    m = n >> 1
    return float(s[m]) if (n & 1) else 0.5 * (s[m - 1] + s[m])


def _size_bucket(sz: int) -> str:
    if sz <= 2:
        return "2"
    if sz <= 8:
        return "4-8"
    if sz <= 64:
        return "16-64"
    return "128-256"


def _compare_metric_int(values: list[int], noise_gates: list[int], min_ns: int) -> tuple[float, float, list[float], list[int]]:
    """Fast exact mirror of tilexr-straggler compare_metric (freq=1GHz => cycles==ns).
    Returns (center, mad, deviations_ns, flags) where flag 1=slow/later, -1=fast/earlier, 0=normal.
    """
    n = len(values)
    sv = sorted(values)
    m = n >> 1
    center = float(sv[m]) if (n & 1) else 0.5 * (sv[m - 1] + sv[m])
    devs = [v - center for v in values]
    two = (n == 2)
    if two:
        robust = 0.0
        devs = [d * 2.0 for d in devs]
        mad = abs(values[0] - values[1]) * 0.5
    else:
        ad = sorted(abs(d) for d in devs)
        mad = float(ad[m]) if (n & 1) else 0.5 * (ad[m - 1] + ad[m])
        robust = 4.4478 * mad
    flags = [0] * n
    for i in range(n):
        thr = min_ns if min_ns >= noise_gates[i] else noise_gates[i]
        if robust > thr:
            thr = robust
        d = devs[i]
        if d > thr:
            flags[i] = 1
        elif d < -thr:
            flags[i] = -1
    return center, robust, devs, flags


def _top_push(heap: list, k: int, score: float, payload: tuple):
    if len(heap) < k:
        heapq.heappush(heap, (score, payload))
    elif score > heap[0][0]:
        heapq.heapreplace(heap, (score, payload))


def _fam_stats(counts: dict, min_rounds: int = MIN_ROUNDS, frac: float = PERSIST_FRAC) -> set:
    out = set()
    for key, pair in counts.items():
        valid, slow = pair
        if valid >= min_rounds and (slow / valid) >= frac:
            out.add(key)
    return out


def _prf(sampled: set, gt: set) -> dict:
    inter = len(sampled & gt)
    rec = (100.0 * inter / len(gt)) if gt else None
    prec = (100.0 * inter / len(sampled)) if sampled else (100.0 if not gt else 0.0)
    return {
        "gt": len(gt), "pred": len(sampled), "tp": inter,
        "recall_pct": round(rec, 2) if rec is not None else None,
        "precision_pct": round(prec, 2),
    }


def _lane_name(lcode: int) -> str:
    return ("collective", "batch", "send", "recv")[lcode]


def main() -> int:
    t0 = time.perf_counter()
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        work_dir = Path(args["work_dir"])
        shard_dir = work_dir / "shards"
        meta = json.loads((work_dir / "meta.json").read_text(encoding="utf-8"))
        part1 = json.loads((work_dir / "part1_summary.json").read_text(encoding="utf-8"))
        num_buckets = int(meta["num_buckets"])
        comm_names = {int(k): v for k, v in meta["comm_names"].items()}
        comm_sizes = {int(k): int(v) for k, v in meta["comm_sizes"].items()}
        comm_ops = {int(k): v for k, v in meta["comm_ops"].items()}
        rank_err = [int(meta["rank_clocks"][str(r)]["error_ns"]) for r in range(256)]

        # Lookup baseline sampled ops and bytes from Part 1 (S=10)
        p1_t2 = {(r["cfg"], r["S"]): r for r in part1["table2_rows"]}
        # Approximate exact v3 marginal bytes per extra kept record from Part 1 (v3_full S=10 normal bytes vs sampled)
        # Plus compute exact normal bytes dynamically from seq/dur inside each bucket!
        t1_total_ops = int(part1["table1"]["total_ops"])

        # Trackers across all buckets
        total_records = 0
        flagged_skipped = 0
        single_rank_skipped = 0
        dup_key_skipped = 0
        p2p_records = 0
        total_rounds_cmp = 0
        full_rounds_cmp = 0
        partial_rounds_cmp = 0
        rounds_by_size = Counter()
        size_mismatch_rounds = 0

        # Persistent family counts: family = (cid, lane_key, rank) -> [valid, slow]
        # Primary = 1ms, Sens = 200us
        def _new_fam_map():
            return defaultdict(lambda: [0, 0])

        gt_dur_1m = _new_fam_map()
        gt_beg_1m = _new_fam_map()
        gt_end_1m = _new_fam_map()
        gt_dur_200u = _new_fam_map()
        gt_beg_200u = _new_fam_map()

        cfg_dur_1m = {cfg: _new_fam_map() for cfg in CONFIGS}
        cfg_beg_1m = {cfg: _new_fam_map() for cfg in CONFIGS}
        cfg_dur_200u = {cfg: _new_fam_map() for cfg in CONFIGS}
        cfg_beg_200u = {cfg: _new_fam_map() for cfg in CONFIGS}

        # Top-100 slowest calls (duration dev & late_arrival dev)
        # Keep top-100 raw + top-100 distinct (cid, lane, step, rank) isolated (one worst per family per step)
        top_dur_heap: list = []
        top_beg_heap: list = []
        top_dur_iso_best: dict = {}  # (cid, lane, step, rank) -> (dev, payload)
        top_beg_iso_best: dict = {}
        # Also record per-comm max deviation & slow event counts
        gt_slow_calls_dur_1m = 0
        gt_slow_calls_beg_1m = 0
        gt_slow_calls_dur_200u = 0
        gt_slow_calls_beg_200u = 0

        # Anomaly always-keep ablation (local rule: dur > max(3*sig_med_dur, T) OR gap > max(3*sig_med_gap, T))
        # Track for each (cfg, T): extra_ops, extra_bytes_est, extra_dur_only, extra_gap_only, extra_both
        # Track non-baseline triggered rounds: total_triggered_rounds, missing_part_rounds, complete_rounds, by size bucket
        anom_extra_ops = {(cfg, T): 0 for cfg in CONFIGS for T in T_LIST_NS}
        anom_extra_bytes_est = {(cfg, T): 0 for cfg in CONFIGS for T in T_LIST_NS}
        anom_extra_sig81 = {(cfg, T): 0 for cfg in CONFIGS for T in T_LIST_NS}
        anom_trigger_cause = {T: [0, 0, 0] for T in T_LIST_NS}  # [dur_only, gap_only, both]
        anom_all_raw_cnt = {T: 0 for T in T_LIST_NS}
        anom_rounds_total = {(cfg, T): 0 for cfg in CONFIGS for T in T_LIST_NS}
        anom_rounds_missing = {(cfg, T): 0 for cfg in CONFIGS for T in T_LIST_NS}
        anom_rounds_complete = {(cfg, T): 0 for cfg in CONFIGS for T in T_LIST_NS}
        anom_rounds_by_sz = {(cfg, T, sb): [0, 0] for cfg in CONFIGS for T in T_LIST_NS for sb in ("2", "4-8", "16-64", "128-256")}
        # Track baseline participant completeness too (sanity check!)
        base_rounds_total = {cfg: 0 for cfg in CONFIGS}
        base_rounds_missing = {cfg: 0 for cfg in CONFIGS}
        # Track exact local anomaly trigger count per (cid, lane, rank, step) -> no, too big; check sig median distribution
        sig_med_durs = []
        sig_med_gaps = []
        # Also track Top-N bucket counts for indirect hit check in Pass 2: store all Top-100 IDs after Pass 1!
        # Wait: to check whether an anomaly-triggered record in a Top-100 round is missing_participant,
        # attach anom_flags_bits (3 bits for T=2,5,10ms) and sig_med_dur/gap directly into Top-100 payload!

        # Helper to estimate marginal bytes of one extra normal v3 record (shift=8)
        def _vlen(v: int) -> int:
            if v < 128: return 1
            if v < 16384: return 2
            if v < 2097152: return 3
            if v < 268435456: return 4
            return 5

        iter_unpack = _SHARD_REC.iter_unpack
        dur_gate = 2 * MARKER_NOISE_NS

        p2p_gt2_total = 0
        for b in range(num_buckets):
            bpath = shard_dir / f"b_{b:02d}.bin"
            raw = bpath.read_bytes()
            if not raw:
                continue
            total_records += len(raw) // _REC_SIZE

            # Pre-scan P2P comm rank sets (for exact 2-rank sender->receiver pairing)
            comm_ranks_p2p = defaultdict(set)
            for rec in iter_unpack(raw):
                cid, lcode, flg, r = rec[0], rec[1], rec[2], rec[3]
                if not flg and lcode in (2, 3):
                    comm_ranks_p2p[cid].add(r)
            p2p_rmin = {cid: min(rs) for cid, rs in comm_ranks_p2p.items() if len(rs) == 2}
            p2p_gt2_total += sum(1 for rs in comm_ranks_p2p.values() if len(rs) > 2)

            # 1) Collect per-(rank, sig_local) dur & gap lists for exact medians (flags == 0 only)
            sig_durs = defaultdict(list)
            sig_gaps = defaultdict(list)
            sig_min_k = {}
            rounds = defaultdict(list)

            for rec in iter_unpack(raw):
                cid, lcode, flg, r, peer, step, k, seq, sig_l, beg_ns, dur_ns, gap_ns, ridx = rec
                if flg or dur_ns <= 0:
                    flagged_skipped += 1
                    continue
                if comm_sizes[cid] < 2:
                    single_rank_skipped += 1
                    continue
                skey = (r, sig_l)
                sig_durs[skey].append(dur_ns)
                if gap_ns >= 0:
                    sig_gaps[skey].append(gap_ns)
                mk = sig_min_k.get(skey)
                if mk is None or k < mk:
                    sig_min_k[skey] = k

                if lcode in (2, 3):
                    p2p_records += 1
                    rmin = p2p_rmin.get(cid)
                    if rmin is not None:
                        # Exact directed edge: 4 = rmin->rmax, 5 = rmax->rmin
                        l2h = (lcode == 2) if (r == rmin) else (lcode == 3)
                        rkey = (cid, 4 if l2h else 5, -1, step, seq)
                    else:
                        rkey = (cid, 4 if lcode == 2 else 5, peer, step, seq)
                else:
                    rkey = (cid, lcode, -1, step, seq)
                rounds[rkey].append((r, beg_ns, dur_ns, gap_ns, k, sig_l, ridx, lcode, peer))

            # Exact medians per (rank, sig_local)
            med_dur = {}
            med_gap = {}
            for skey, dl in sig_durs.items():
                dl.sort()
                md = _median_sorted(dl)
                med_dur[skey] = md
                if b == 0:
                    sig_med_durs.append(md)
            for skey, gl in sig_gaps.items():
                gl.sort()
                mg = _median_sorted(gl)
                med_gap[skey] = mg
                if b == 0:
                    sig_med_gaps.append(mg)
            del sig_durs, sig_gaps

            # Precompute local anomaly bitmask + extra marginal bytes per record while evaluating rounds
            # Note: marginal byte of inserting an extra record into normal v3 stream ~ 1 (hdr) + var(seq_d) + var(dq) + var(dur>>8)
            # For extra records that break seq_code==2, +1B for seq_code, plus avg 2-3B for dq, 1-2B for dur>>8 (~6-7 B).
            # For precision, compute record's own (dur_ns + 128) >> 8 varlen + 4B (hdr+seq+dq avg) — we'll also note exact ±1B bound!
            for rkey, items in rounds.items():
                cid, lcode, peer, step, seq = rkey
                n = len(items)
                if n < 2:
                    continue
                # Deduplicate by rank (skip duplicate rank rows if any)
                seen_r = set()
                uniq = []
                for it in items:
                    if it[0] in seen_r:
                        dup_key_skipped += 1
                        continue
                    seen_r.add(it[0])
                    uniq.append(it)
                n = len(uniq)
                if n < 2:
                    continue
                csz = comm_sizes[cid]
                sb = _size_bucket(csz)
                total_rounds_cmp += 1
                rounds_by_size[sb] += 1
                if n == csz:
                    full_rounds_cmp += 1
                else:
                    partial_rounds_cmp += 1
                    if n > csz:
                        size_mismatch_rounds += 1

                ranks = [it[0] for it in uniq]
                begs = [it[1] for it in uniq]
                durs = [it[2] for it in uniq]
                gaps = [it[3] for it in uniq]
                ks = [it[4] for it in uniq]
                sigls = [it[5] for it in uniq]
                olcodes = [it[7] for it in uniq]
                opeers = [it[8] for it in uniq]

                # Clock gates for arrival (begin/end)
                max_err = max(rank_err[r] for r in ranks)
                arr_gates = [rank_err[r] + max_err + MARKER_NOISE_NS for r in ranks]
                dur_gates = [dur_gate] * n

                # Ground truth compare_samples (duration, begin, end)
                _, thr_d_rob, dev_d, flg_d_1m = _compare_metric_int(durs, dur_gates, MIN_NS_PRIMARY)
                _, thr_b_rob, dev_b, flg_b_1m = _compare_metric_int(begs, arr_gates, MIN_NS_PRIMARY)
                ends = [begs[i] + durs[i] for i in range(n)]
                _, _, dev_e, flg_e_1m = _compare_metric_int(ends, arr_gates, MIN_NS_PRIMARY)

                # Sensitivity 200us (reuse exact devs and robust gate!)
                flg_d_200 = [0] * n
                flg_b_200 = [0] * n
                for i in range(n):
                    td = max(MIN_NS_SENS, dur_gates[i], thr_d_rob)
                    if dev_d[i] > td:
                        flg_d_200[i] = 1
                    elif dev_d[i] < -td:
                        flg_d_200[i] = -1
                    tb = max(MIN_NS_SENS, arr_gates[i], thr_b_rob)
                    if dev_b[i] > tb:
                        flg_b_200[i] = 1
                    elif dev_b[i] < -tb:
                        flg_b_200[i] = -1

                # Compute local anomaly bits per participant for T in {2ms, 5ms, 10ms}
                abits = [0] * n
                for i in range(n):
                    skey = (ranks[i], sigls[i])
                    md = med_dur[skey]
                    mg = med_gap.get(skey, 0.0)
                    d_i = durs[i]
                    g_i = gaps[i]
                    md3 = 3.0 * md
                    mg3 = 3.0 * mg
                    mask = 0
                    for ti, T in enumerate(T_LIST_NS):
                        dt = d_i > (md3 if md3 >= T else T)
                        gt = (g_i >= 0) and (g_i > (mg3 if mg3 >= T else T))
                        if dt or gt:
                            mask |= (1 << ti)
                            anom_all_raw_cnt[T] += 1
                            if dt and gt:
                                anom_trigger_cause[T][2] += 1
                            elif dt:
                                anom_trigger_cause[T][0] += 1
                            else:
                                anom_trigger_cause[T][1] += 1
                    abits[i] = mask

                # Update GT persistent families & Top-100 heaps
                lkey = lcode if peer == -1 else (lcode, peer)
                for i in range(n):
                    r = ranks[i]
                    fkey = (cid, lkey, r)
                    fd = gt_dur_1m[fkey]; fd[0] += 1
                    if flg_d_1m[i] == 1:
                        fd[1] += 1; gt_slow_calls_dur_1m += 1
                    fb = gt_beg_1m[fkey]; fb[0] += 1
                    if flg_b_1m[i] == 1:
                        fb[1] += 1; gt_slow_calls_beg_1m += 1
                    fe = gt_end_1m[fkey]; fe[0] += 1
                    if flg_e_1m[i] == 1:
                        fe[1] += 1
                    fd2 = gt_dur_200u[fkey]; fd2[0] += 1
                    if flg_d_200[i] == 1:
                        fd2[1] += 1; gt_slow_calls_dur_200u += 1
                    fb2 = gt_beg_200u[fkey]; fb2[0] += 1
                    if flg_b_200[i] == 1:
                        fb2[1] += 1; gt_slow_calls_beg_200u += 1

                    # Top-100 duration deviation
                    if dev_d[i] > 0:
                        thr_eff = max(MIN_NS_PRIMARY, dur_gates[i], thr_d_rob)
                        payload = (cid, olcodes[i], opeers[i], step, seq, r, ks[i], durs[i], gaps[i], dev_d[i], thr_eff, flg_d_1m[i], flg_b_1m[i], abits[i], csz, n, b, med_dur[(r, sigls[i])], med_gap.get((r, sigls[i]), -1.0))
                        _top_push(top_dur_heap, 100, dev_d[i], payload)
                        ikey = (cid, lkey, step, r)
                        prev_i = top_dur_iso_best.get(ikey)
                        if prev_i is None or dev_d[i] > prev_i[0]:
                            top_dur_iso_best[ikey] = (dev_d[i], payload)
                    if dev_b[i] > 0:
                        thr_eff = max(MIN_NS_PRIMARY, arr_gates[i], thr_b_rob)
                        payload = (cid, olcodes[i], opeers[i], step, seq, r, ks[i], durs[i], gaps[i], dev_b[i], thr_eff, flg_d_1m[i], flg_b_1m[i], abits[i], csz, n, b, med_dur[(r, sigls[i])], med_gap.get((r, sigls[i]), -1.0))
                        _top_push(top_beg_heap, 100, dev_b[i], payload)
                        ikey = (cid, lkey, step, r)
                        prev_i = top_beg_iso_best.get(ikey)
                        if prev_i is None or dev_b[i] > prev_i[0]:
                            top_beg_iso_best[ikey] = (dev_b[i], payload)

                # Evaluate sampling configs (kf, oe) + local anomaly ablation
                # Baseline kept mask per participant (same lane ordinal k in step across ranks unless drops shifted k!)
                for cfg in CONFIGS:
                    kf, oe = cfg
                    kept_idx = [i for i in range(n) if ks[i] < kf or (ks[i] - kf) % oe == 0]
                    nk = len(kept_idx)
                    if nk > 0:
                        base_rounds_total[cfg] += 1
                        if nk < n:
                            base_rounds_missing[cfg] += 1
                    if nk >= 2:
                        kr = [ranks[i] for i in kept_idx]
                        kb = [begs[i] for i in kept_idx]
                        kd = [durs[i] for i in kept_idx]
                        km = max(rank_err[r] for r in kr)
                        kag = [rank_err[r] + km + MARKER_NOISE_NS for r in kr]
                        kdg = [dur_gate] * nk
                        _, kd_rob, kd_dev, kd_f1 = _compare_metric_int(kd, kdg, MIN_NS_PRIMARY)
                        _, kb_rob, kb_dev, kb_f1 = _compare_metric_int(kb, kag, MIN_NS_PRIMARY)
                        for j, ii in enumerate(kept_idx):
                            fkey = (cid, lkey, kr[j])
                            c1 = cfg_dur_1m[cfg][fkey]; c1[0] += 1
                            if kd_f1[j] == 1: c1[1] += 1
                            c2 = cfg_beg_1m[cfg][fkey]; c2[0] += 1
                            if kb_f1[j] == 1: c2[1] += 1
                            c3 = cfg_dur_200u[cfg][fkey]; c3[0] += 1
                            if kd_dev[j] > max(MIN_NS_SENS, kdg[j], kd_rob): c3[1] += 1
                            c4 = cfg_beg_200u[cfg][fkey]; c4[0] += 1
                            if kb_dev[j] > max(MIN_NS_SENS, kag[j], kb_rob): c4[1] += 1

                    # Anomaly ablation: check participants NOT in baseline kept_idx
                    # (Wait: if some ranks kept baseline and others didn't due to k-shift, handle cleanly!)
                    kept_set = set(kept_idx)
                    for ti, T in enumerate(T_LIST_NS):
                        bit = 1 << ti
                        trig_n = 0
                        for i in range(n):
                            if i in kept_set:
                                continue
                            if abits[i] & bit:
                                trig_n += 1
                                anom_extra_ops[(cfg, T)] += 1
                                # Estimate marginal encoded bytes of 1 extra normal v3 record (shift=8):
                                # 1B header + ~1B seq_code + ~3B zigzag_dq + varlen((dur+128)>>8)
                                anom_extra_bytes_est[(cfg, T)] += 5 + _vlen((durs[i] + 128) >> 8)
                                if sig_min_k.get((ranks[i], sigls[i]), 0) >= kf:
                                    anom_extra_sig81[(cfg, T)] += 101  # avg 0x81 sig size
                        if trig_n > 0:
                            # Count non-baseline round only when nk == 0 (purely anomaly-triggered round)
                            # If nk > 0, it's already counted in baseline
                            if nk == 0:
                                anom_rounds_total[(cfg, T)] += 1
                                anom_rounds_by_sz[(cfg, T, sb)][0] += 1
                                if trig_n < n:
                                    anom_rounds_missing[(cfg, T)] += 1
                                    anom_rounds_by_sz[(cfg, T, sb)][1] += 1
                                else:
                                    anom_rounds_complete[(cfg, T)] += 1

            # Also keep top-100 isolated cap tight every bucket
            if len(top_dur_iso_best) > 2000:
                keep_d = sorted(top_dur_iso_best.items(), key=lambda kv: kv[1][0], reverse=True)[:400]
                top_dur_iso_best = dict(keep_d)
            if len(top_beg_iso_best) > 2000:
                keep_b = sorted(top_beg_iso_best.items(), key=lambda kv: kv[1][0], reverse=True)[:400]
                top_beg_iso_best = dict(keep_b)

            del raw, rounds
            if (b + 1) % 8 == 0 or b == num_buckets - 1:
                rc, rp = _rss_mb()
                (work_dir / "p2_progress.txt").write_text(
                    f"bucket={b+1}/{num_buckets} elapsed_s={time.perf_counter()-t0:.1f} rss_mb={rc:.1f} peak_rss_mb={rp:.1f}\n",
                    encoding="utf-8",
                )

        # Finalize Top-100 lists (descending dev)
        top_dur = [p for _, p in sorted(top_dur_heap, key=lambda x: x[0], reverse=True)]
        top_beg = [p for _, p in sorted(top_beg_heap, key=lambda x: x[0], reverse=True)]
        top_dur_iso = [v[1] for _, v in sorted(top_dur_iso_best.items(), key=lambda kv: kv[1][0], reverse=True)[:100]]
        top_beg_iso = [v[1] for _, v in sorted(top_beg_iso_best.items(), key=lambda kv: kv[1][0], reverse=True)[:100]]

        # Pass 2: exact indirect-hit check for Top-100 calls via next sampled point's late_arrival / gap!
        # Collect target (bucket, cid, lcode, peer, step, rank, k) -> next k' in (k+1 .. k+8)
        def _collect_targets(plist):
            tgts = defaultdict(list)
            for idx, p in enumerate(plist):
                cid, lcode, peer, step, seq, r, k = p[0], p[1], p[2], p[3], p[4], p[5], p[6]
                b = cid % num_buckets
                tgts[b].append((cid, lcode, peer, step, r, k, seq))
            return tgts

        all_top_lists = {"dur_raw": top_dur, "beg_raw": top_beg, "dur_iso": top_dur_iso, "beg_iso": top_beg_iso}
        needed_buckets = set()
        # For each Top-100 item and each (kf, oe), find the very next kept k_next > k on same (cid, lcode, peer, step, r)
        # Re-read only needed buckets to get (cid, lcode, peer, step, seq_next) arrival deviation + gap_ns of k_next!
        target_queries = defaultdict(set)  # b -> set of (cid, lcode, peer, step, r)
        for plist in all_top_lists.values():
            for p in plist:
                cid, lcode, peer, step, seq, r, k = p[0], p[1], p[2], p[3], p[4], p[5], p[6]
                b = cid % num_buckets
                needed_buckets.add(b)
                target_queries[b].add((cid, lcode, peer, step, r))

        # Map (cid, orig_lcode, orig_peer, step, r, k) -> (seq, beg_ns, gap_ns)
        # First collect neighbor (k_next in k+1..k+12) seqs, and compute their round-level late_arrival dev!
        neighbor_info = {}  # (cid, lcode, peer, step, r) -> sorted list of (k, seq, gap_ns, beg_ns)
        neighbor_rounds_need = defaultdict(set)  # b -> set of (cid, p2p_or_lcode, p2p_peer, step, seq)
        target_k_by_lane = defaultdict(list)
        for plist in all_top_lists.values():
            for p in plist:
                cid, lcode, peer, step, seq, r, k = p[0], p[1], p[2], p[3], p[4], p[5], p[6]
                target_k_by_lane[(cid, lcode, peer, step, r)].append(k)

        p2p_rmin_all = {}
        for b in sorted(needed_buckets):
            raw = (shard_dir / f"b_{b:02d}.bin").read_bytes()
            tqs = target_queries[b]
            p2p_rs = defaultdict(set)
            for rec in iter_unpack(raw):
                cid, lcode, flg, r = rec[0], rec[1], rec[2], rec[3]
                if not flg and lcode in (2, 3):
                    p2p_rs[cid].add(r)
            for cid, rs in p2p_rs.items():
                if len(rs) == 2:
                    p2p_rmin_all[cid] = min(rs)
            for rec in iter_unpack(raw):
                cid, lcode, flg, r, peer, step, k, seq, sig_l, beg_ns, dur_ns, gap_ns, ridx = rec
                if flg or dur_ns <= 0:
                    continue
                qk = (cid, lcode, peer, step, r)
                if qk in tqs:
                    ks_t = target_k_by_lane[qk]
                    if any(kt < k <= kt + 12 for kt in ks_t):
                        if lcode in (2, 3) and cid in p2p_rmin_all:
                            l2h = (lcode == 2) if (r == p2p_rmin_all[cid]) else (lcode == 3)
                            rk = (cid, 4 if l2h else 5, -1, step, seq)
                        else:
                            rk = (cid, (4 if lcode == 2 else 5) if lcode in (2, 3) else lcode, peer if lcode in (2, 3) else -1, step, seq)
                        neighbor_info.setdefault(qk, []).append((k, seq, gap_ns, beg_ns, rk))
                        neighbor_rounds_need[b].add(rk)
            del raw

        # Now compute exact compare_samples late_arrival deviation for those neighbor rounds
        nr_dev = {}  # (rk, r) -> (dev_beg_ns, thr_ns, is_late)
        for b in sorted(neighbor_rounds_need):
            raw = (shard_dir / f"b_{b:02d}.bin").read_bytes()
            need = neighbor_rounds_need[b]
            grp = defaultdict(list)
            for rec in iter_unpack(raw):
                cid, lcode, flg, r, peer, step, k, seq, sig_l, beg_ns, dur_ns, gap_ns, ridx = rec
                if flg or dur_ns <= 0:
                    continue
                if lcode in (2, 3) and cid in p2p_rmin_all:
                    l2h = (lcode == 2) if (r == p2p_rmin_all[cid]) else (lcode == 3)
                    rk = (cid, 4 if l2h else 5, -1, step, seq)
                else:
                    rk = (cid, (4 if lcode == 2 else 5) if lcode in (2, 3) else lcode, peer if lcode in (2, 3) else -1, step, seq)
                if rk in need:
                    grp[rk].append((r, beg_ns))
            for rk, items in grp.items():
                seen = set()
                u = []
                for it in items:
                    if it[0] not in seen:
                        seen.add(it[0]); u.append(it)
                if len(u) < 2:
                    continue
                ranks = [it[0] for it in u]
                begs = [it[1] for it in u]
                me = max(rank_err[r] for r in ranks)
                ag = [rank_err[r] + me + MARKER_NOISE_NS for r in ranks]
                _, rob, devs, flgs = _compare_metric_int(begs, ag, MIN_NS_PRIMARY)
                for i in range(len(u)):
                    thr = max(MIN_NS_PRIMARY, ag[i], rob)
                    nr_dev[(rk, ranks[i])] = (devs[i], thr, flgs[i] == 1)
            del raw

        for qk in neighbor_info:
            neighbor_info[qk].sort(key=lambda x: x[0])

        # Evaluate Top-100 recall (direct / indirect via next sampled late_arrival or gap > max(3*med_gap, 1ms) / missed)
        def _eval_top100(plist, cfg):
            kf, oe = cfg
            direct = 0
            indirect_late = 0
            indirect_gap = 0
            missed = 0
            missed_samples = []
            # With anomaly rule T in {2,5,10}ms
            anom_gain = {T: 0 for T in T_LIST_NS}
            anom_gain_from_missed = {T: 0 for T in T_LIST_NS}
            for p in plist:
                cid, lcode, peer, step, seq, r, k, dur_ns, gap_ns, dev_ns, thr_ns, fd1, fb1, abits, csz, npart, bkt, md, mg = p
                is_dir = (k < kf or (k - kf) % oe == 0)
                if is_dir:
                    direct += 1
                    continue
                # Find first sampled k_next > k within step
                qk = (cid, lcode, peer, step, r)
                nb_list = neighbor_info.get(qk, [])
                nxt = None
                for nk, nseq, ngap, nbeg, nrk in nb_list:
                    if nk > k and (nk < kf or (nk - kf) % oe == 0):
                        nxt = (nk, nseq, ngap, nrk)
                        break
                hit_late = False
                hit_gap = False
                nxt_late_dev = None
                if nxt is not None:
                    nk, nseq, ngap, nrk = nxt
                    nd = nr_dev.get((nrk, r))
                    if nd is not None:
                        nxt_late_dev = nd[0]
                        if nd[2]:
                            hit_late = True
                    # Gap indirect: next call gap > max(3*sig_med_gap, 1ms)
                    if mg >= 0 and ngap >= 0 and ngap > max(3.0 * mg, MIN_NS_PRIMARY):
                        hit_gap = True
                if hit_late:
                    indirect_late += 1
                elif hit_gap:
                    indirect_gap += 1
                else:
                    missed += 1
                    if len(missed_samples) < 5:
                        missed_samples.append({
                            "comm": _redact(comm_names[cid]),
                            "op": comm_ops[cid][0] if comm_ops[cid] else "?",
                            "size": csz, "step": step, "k": k, "rank": r,
                            "dur_ms": round(dur_ns / 1e6, 3),
                            "dev_ms": round(dev_ns / 1e6, 3),
                            "gap_ms": round(gap_ns / 1e6, 3) if gap_ns >= 0 else None,
                            "med_dur_ms": round(md / 1e6, 3),
                            "med_gap_ms": round(mg / 1e6, 3) if mg >= 0 else None,
                            "next_k": nxt[0] if nxt else None,
                            "next_late_dev_ms": round(nxt_late_dev / 1e6, 3) if nxt_late_dev is not None else None,
                        })
                for ti, T in enumerate(T_LIST_NS):
                    if abits & (1 << ti):
                        anom_gain[T] += 1
                        if not (hit_late or hit_gap):
                            anom_gain_from_missed[T] += 1
            tot = len(plist)
            return {
                "n": tot, "direct": direct,
                "indirect_late": indirect_late, "indirect_gap": indirect_gap,
                "missed": missed,
                "direct_pct": round(100.0 * direct / tot, 1) if tot else 0.0,
                "total_hit_pct": round(100.0 * (direct + indirect_late + indirect_gap) / tot, 1) if tot else 0.0,
                "anom_direct_gain": {str(T // 1_000_000): anom_gain[T] for T in T_LIST_NS},
                "anom_new_over_indirect": {str(T // 1_000_000): anom_gain_from_missed[T] for T in T_LIST_NS},
                "missed_samples": missed_samples,
            }

        # Summarize GT persistent families
        gt_fam_d1 = _fam_stats(gt_dur_1m)
        gt_fam_b1 = _fam_stats(gt_beg_1m)
        gt_fam_e1 = _fam_stats(gt_end_1m)
        gt_fam_d200 = _fam_stats(gt_dur_200u)
        gt_fam_b200 = _fam_stats(gt_beg_200u)

        # Evaluate all 8 configs
        cfg_results = []
        mib = 1024 * 1024
        for cfg in CONFIGS:
            kf, oe = cfg
            cname = f"kf{kf}_oe{oe}"
            base_row = p1_t2[(cname, 10)]
            base_bytes = base_row["total_bytes"]
            base_ops = base_row["kept_ops"]
            row = {
                "cfg": cname,
                "base_ops": base_ops, "base_bytes": base_bytes,
                "base_miss_rounds": base_rounds_missing[cfg],
                "base_tot_rounds": base_rounds_total[cfg],
                "persist_dur_1m": _prf(_fam_stats(cfg_dur_1m[cfg]), gt_fam_d1),
                "persist_beg_1m": _prf(_fam_stats(cfg_beg_1m[cfg]), gt_fam_b1),
                "persist_dur_200u": _prf(_fam_stats(cfg_dur_200u[cfg]), gt_fam_d200),
                "persist_beg_200u": _prf(_fam_stats(cfg_beg_200u[cfg]), gt_fam_b200),
                "top100_dur_raw": _eval_top100(top_dur, cfg),
                "top100_beg_raw": _eval_top100(top_beg, cfg),
                "top100_dur_iso": _eval_top100(top_dur_iso, cfg),
                "top100_beg_iso": _eval_top100(top_beg_iso, cfg),
                "anomaly": {},
            }
            for T in T_LIST_NS:
                tkey = f"{T // 1_000_000}ms"
                e_ops = anom_extra_ops[(cfg, T)]
                e_b = anom_extra_bytes_est[(cfg, T)] + anom_extra_sig81[(cfg, T)]
                e_pct = 100.0 * e_b / base_bytes if base_bytes else 0.0
                tot_r = anom_rounds_total[(cfg, T)]
                mis_r = anom_rounds_missing[(cfg, T)]
                com_r = anom_rounds_complete[(cfg, T)]
                by_sz = {}
                for sb in ("2", "4-8", "16-64", "128-256"):
                    st, sm = anom_rounds_by_sz[(cfg, T, sb)]
                    by_sz[sb] = {"tot": st, "miss": sm, "miss_pct": round(100.0 * sm / st, 2) if st else None}
                row["anomaly"][tkey] = {
                    "extra_ops": e_ops,
                    "extra_ops_pct": round(100.0 * e_ops / base_ops, 2) if base_ops else 0.0,
                    "extra_bytes_est": e_b,
                    "extra_sig81_est": anom_extra_sig81[(cfg, T)],
                    "extra_bytes_pct": round(e_pct, 2),
                    "extra_20k_mib_per_step": round((e_b / 10.0) * (20000 / 256) / mib, 2),
                    "tot_20k_mib_per_step": round(((base_bytes + e_b) / 10.0) * (20000 / 256) / mib, 2),
                    "anom_rounds_total": tot_r,
                    "anom_rounds_missing": mis_r,
                    "anom_rounds_complete": com_r,
                    "missing_participant_pct": round(100.0 * mis_r / tot_r, 2) if tot_r else 0.0,
                    "by_size": by_sz,
                }
            cfg_results.append(row)

        # Describe Top-5 worst GT duration & begin calls
        def _fmt_top(plist):
            out = []
            for p in plist[:8]:
                out.append({
                    "comm": _redact(comm_names[p[0]]), "op": comm_ops[p[0]][0] if comm_ops[p[0]] else "?",
                    "size": p[14], "n": p[15], "step": p[3], "k": p[6], "rank": p[5],
                    "dur_ms": round(p[7] / 1e6, 3), "dev_ms": round(p[9] / 1e6, 3),
                    "thr_ms": round(p[10] / 1e6, 3),
                    "gap_ms": round(p[8] / 1e6, 3) if p[8] >= 0 else None,
                    "med_dur_ms": round(p[17] / 1e6, 3),
                    "med_gap_ms": round(p[18] / 1e6, 3) if p[18] >= 0 else None,
                    "abits": p[13],
                })
            return out

        rss_c, rss_p = _rss_mb()
        wall_s = round(time.perf_counter() - t0, 2)
        summary = {
            "perf": {"wall_s": wall_s, "rss_mb": round(rss_c, 1), "peak_rss_mb": round(rss_p, 1)},
            "coverage": {
                "total_records": total_records, "flagged_skipped": flagged_skipped,
                "single_rank_skipped": single_rank_skipped, "dup_key_skipped": dup_key_skipped,
                "p2p_records": p2p_records, "p2p_gt2_comms": p2p_gt2_total, "total_rounds_cmp": total_rounds_cmp,
                "full_rounds_cmp": full_rounds_cmp, "partial_rounds_cmp": partial_rounds_cmp,
                "size_mismatch_rounds": size_mismatch_rounds,
                "rounds_by_size": dict(rounds_by_size),
                "gt_slow_calls_dur_1m": gt_slow_calls_dur_1m,
                "gt_slow_calls_beg_1m": gt_slow_calls_beg_1m,
                "gt_slow_calls_dur_200u": gt_slow_calls_dur_200u,
                "gt_slow_calls_beg_200u": gt_slow_calls_beg_200u,
                "gt_persist_families": {
                    "dur_1m": len(gt_fam_d1), "beg_1m": len(gt_fam_b1), "end_1m": len(gt_fam_e1),
                    "dur_200u": len(gt_fam_d200), "beg_200u": len(gt_fam_b200),
                },
                "anom_trigger_cause_all_ops": {
                    f"{T // 1_000_000}ms": {
                        "total": anom_all_raw_cnt[T],
                        "dur_only": anom_trigger_cause[T][0],
                        "gap_only": anom_trigger_cause[T][1],
                        "both": anom_trigger_cause[T][2],
                    }
                    for T in T_LIST_NS
                },
                "sig_med_dur_ms_b0_p50_p95_max": (
                    [round(sorted(sig_med_durs)[len(sig_med_durs)//2]/1e6, 3),
                     round(sorted(sig_med_durs)[int(len(sig_med_durs)*0.95)]/1e6, 3),
                     round(max(sig_med_durs)/1e6, 3)] if sig_med_durs else []
                ),
            },
            "top_dur_head": _fmt_top(top_dur),
            "top_beg_head": _fmt_top(top_beg),
            "top_dur_iso_head": _fmt_top(top_dur_iso),
            "configs": cfg_results,
        }
        (work_dir / "part2_summary.json").write_text(json.dumps(summary, ensure_ascii=True, indent=1), encoding="utf-8")

        # Slim stdout JSON strictly under 24 KB (drop repeated missed_samples except kf4_oe5/kf8_oe5)
        slim_cfgs = []
        for row in cfg_results:
            sc = {
                "c": row["cfg"],
                "pd1": row["persist_dur_1m"], "pb1": row["persist_beg_1m"],
                "pd2": row["persist_dur_200u"], "pb2": row["persist_beg_200u"],
                "t_dr": {k: v for k, v in row["top100_dur_raw"].items() if k != "missed_samples"},
                "t_br": {k: v for k, v in row["top100_beg_raw"].items() if k != "missed_samples"},
                "t_di": {k: v for k, v in row["top100_dur_iso"].items() if k != "missed_samples"},
                "t_bi": {k: v for k, v in row["top100_beg_iso"].items() if k != "missed_samples"},
                "an": {
                    tk: {kk: vv for kk, vv in tv.items() if kk != "by_size"}
                    for tk, tv in row["anomaly"].items()
                },
            }
            if row["cfg"] in ("kf4_oe5", "kf8_oe5"):
                sc["miss_di"] = row["top100_dur_iso"]["missed_samples"][:3]
                sc["miss_bi"] = row["top100_beg_iso"]["missed_samples"][:3]
                sc["an_sz"] = {tk: tv["by_size"] for tk, tv in row["anomaly"].items()}
            slim_cfgs.append(sc)
        slim = {
            "perf": summary["perf"],
            "coverage": summary["coverage"],
            "top_dur_head": summary["top_dur_head"][:5],
            "top_beg_head": summary["top_beg_head"][:5],
            "configs": slim_cfgs,
            "saved_json": str(work_dir / "part2_summary.json"),
        }
        payload = json.dumps(slim, ensure_ascii=True)
        if len(payload) > 25000:
            for sc in slim["configs"]:
                sc.pop("t_dr", None)
                sc.pop("t_br", None)
            payload = json.dumps(slim, ensure_ascii=True)
        sys.stdout.write(payload + "\n")
        return 0
    except Exception as exc:
        import traceback
        sys.stdout.write(json.dumps({
            "error": type(exc).__name__, "detail": str(exc)[:400],
            "tb": traceback.format_exc()[-1200:],
        }, ensure_ascii=True) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
