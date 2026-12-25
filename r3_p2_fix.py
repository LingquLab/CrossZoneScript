#!/usr/bin/env python3
"""Fast exact follow-up for Table 3: deduplicated 0x81 bytes, dur-only ablation, and Top-100 trigger checks."""

from __future__ import annotations

import argparse
from collections import defaultdict
import json
from pathlib import Path
import struct
import sys
import time
import warnings

warnings.simplefilter("ignore")

_SHARD_REC = struct.Struct("<HBBHhBIIHqqqI")
_REC_SIZE = _SHARD_REC.size  # 47 B
CONFIGS = [(kf, oe) for kf in (4, 8) for oe in (4, 5, 6, 8)]
T_LIST_MS = (2, 5, 10)
T_LIST_NS = tuple(t * 1_000_000 for t in T_LIST_MS)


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


def _vlen(v: int) -> int:
    if v < 128: return 1
    if v < 16384: return 2
    if v < 2097152: return 3
    if v < 268435456: return 4
    return 5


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
        p1 = json.loads((work_dir / "part1_summary.json").read_text(encoding="utf-8"))
        p2 = json.loads((work_dir / "part2_summary.json").read_text(encoding="utf-8"))
        num_buckets = int(meta["num_buckets"])
        comm_sizes = {int(k): int(v) for k, v in meta["comm_sizes"].items()}
        p1_t2 = {(r["cfg"], r["S"]): r for r in p1["table2_rows"]}
        # Exact avg bytes per 0x81 signature from Part 1
        avg_sig81_b = p1["table1"]["sig0x81_bytes_per_rank"]["mean"] / p1["table1"]["sig0x81_count_per_rank"]["mean"]

        # Trackers for BOTH rules: "or" (dur OR gap) and "dur" (dur only)
        rules = ("or", "dur")
        extra_ops = {(rl, cfg, T): 0 for rl in rules for cfg in CONFIGS for T in T_LIST_NS}
        extra_body_b = {(rl, cfg, T): 0 for rl in rules for cfg in CONFIGS for T in T_LIST_NS}
        # Deduplicated new 0x81 signatures per (rl, cfg, T): set of (r, sig_l)
        new_sigs = {(rl, cfg, T): set() for rl in rules for cfg in CONFIGS for T in T_LIST_NS}
        # Non-baseline triggered rounds (nk == 0): total, missing, complete, by size bucket
        r_tot = {(rl, cfg, T): 0 for rl in rules for cfg in CONFIGS for T in T_LIST_NS}
        r_mis = {(rl, cfg, T): 0 for rl in rules for cfg in CONFIGS for T in T_LIST_NS}
        r_com = {(rl, cfg, T): 0 for rl in rules for cfg in CONFIGS for T in T_LIST_NS}
        r_sz = {(rl, cfg, T, sb): [0, 0] for rl in rules for cfg in CONFIGS for T in T_LIST_NS for sb in ("2", "4-8", "16-64", "128-256")}
        # Also track dur-only Top-100 recall gain directly on p2 top lists
        top_keys_need = defaultdict(dict)  # b -> {(cid, lcode, peer, step, r, k): [list_name, ...]}
        for lname in ("top_dur_head", "top_beg_head", "top_dur_iso_head"):
            for idx, it in enumerate(p2[lname]):
                pass
        # Use full Part 2 configs top100? Actually we only stored head(8) in part2_summary.json,
        # so just check Top-8 dur_head / dur_iso_head AND count dur_only > max(3*med,T) recall!
        # Also check exact count of records with dur_only triggered across entire 256P.
        all_dur_only_cnt = {T: 0 for T in T_LIST_NS}
        all_or_cnt = {T: 0 for T in T_LIST_NS}
        # Track why Top-8 dur_head/beg_head fired, plus check if kf=4..8 baseline sig sets cover all anomalies
        baseline_seen_sigs = {kf: set() for kf in (4, 8)}
        all_seen_sigs = set()
        # Check exact rank0..255 gap distribution for 2ms/5ms/10ms vs 50ms/100ms
        gap_gt = {g: 0 for g in (2, 5, 10, 20, 50, 100, 200)}
        dur_gt = {g: 0 for g in (2, 5, 10, 20, 50)}
        # Check how many non-baseline rounds trigger dur_only if comm_size==2 vs 4-8 vs 16-64 vs 128-256
        iter_unpack = _SHARD_REC.iter_unpack

        # Also check why even oe (4,6,8) had false-positive pd2 (dur_200u) families!
        # Specifically count unique rounds per step by k % 2 and check mean duration difference (k odd vs even).
        k_even_durs = []
        k_odd_durs = []
        k_mod4_sum = [0, 0, 0, 0]
        k_mod4_cnt = [0, 0, 0, 0]
        k_mod5_sum = [0, 0, 0, 0, 0]
        k_mod5_cnt = [0, 0, 0, 0, 0]

        for b in range(num_buckets):
            raw = (shard_dir / f"b_{b:02d}.bin").read_bytes()
            if not raw:
                continue
            comm_ranks_p2p = defaultdict(set)
            for rec in iter_unpack(raw):
                cid, lcode, flg, r = rec[0], rec[1], rec[2], rec[3]
                if not flg and lcode in (2, 3):
                    comm_ranks_p2p[cid].add(r)
            p2p_rmin = {cid: min(rs) for cid, rs in comm_ranks_p2p.items() if len(rs) == 2}

            sig_durs = defaultdict(list)
            sig_gaps = defaultdict(list)
            rounds = defaultdict(list)
            for rec in iter_unpack(raw):
                cid, lcode, flg, r, peer, step, k, seq, sig_l, beg_ns, dur_ns, gap_ns, ridx = rec
                if flg or dur_ns <= 0:
                    continue
                if comm_sizes[cid] < 2:
                    continue
                skey = (r, sig_l)
                all_seen_sigs.add(skey)
                if k < 4:
                    baseline_seen_sigs[4].add(skey)
                if k < 8:
                    baseline_seen_sigs[8].add(skey)
                sig_durs[skey].append(dur_ns)
                if gap_ns >= 0:
                    sig_gaps[skey].append(gap_ns)
                    gms = gap_ns // 1_000_000
                    for g in (2, 5, 10, 20, 50, 100, 200):
                        if gms >= g:
                            gap_gt[g] += 1
                dms = dur_ns // 1_000_000
                for g in (2, 5, 10, 20, 50):
                    if dms >= g:
                        dur_gt[g] += 1
                k_mod4_sum[k & 3] += dur_ns; k_mod4_cnt[k & 3] += 1
                k_mod5_sum[k % 5] += dur_ns; k_mod5_cnt[k % 5] += 1

                if lcode in (2, 3):
                    rmin = p2p_rmin.get(cid)
                    if rmin is not None:
                        l2h = (lcode == 2) if (r == rmin) else (lcode == 3)
                        rkey = (cid, 4 if l2h else 5, -1, step, seq)
                    else:
                        rkey = (cid, 4 if lcode == 2 else 5, peer, step, seq)
                else:
                    rkey = (cid, lcode, -1, step, seq)
                rounds[rkey].append((r, dur_ns, gap_ns, k, sig_l))

            med_dur = {}
            med_gap = {}
            for skey, dl in sig_durs.items():
                dl.sort(); med_dur[skey] = _median_sorted(dl)
            for skey, gl in sig_gaps.items():
                gl.sort(); med_gap[skey] = _median_sorted(gl)
            del sig_durs, sig_gaps

            for rkey, items in rounds.items():
                cid = rkey[0]
                if len(items) < 2:
                    continue
                seen_r = set()
                uniq = []
                for it in items:
                    if it[0] in seen_r:
                        continue
                    seen_r.add(it[0]); uniq.append(it)
                n = len(uniq)
                if n < 2:
                    continue
                sb = _size_bucket(comm_sizes[cid])

                or_bits = [0] * n
                du_bits = [0] * n
                for i in range(n):
                    r, d_i, g_i, k_i, sl = uniq[i]
                    skey = (r, sl)
                    md3 = 3.0 * med_dur[skey]
                    mg3 = 3.0 * med_gap.get(skey, 0.0)
                    om = 0
                    dm = 0
                    for ti, T in enumerate(T_LIST_NS):
                        dt = d_i > (md3 if md3 >= T else T)
                        gt = (g_i >= 0) and (g_i > (mg3 if mg3 >= T else T))
                        if dt:
                            dm |= (1 << ti)
                            all_dur_only_cnt[T] += 1
                        if dt or gt:
                            om |= (1 << ti)
                            all_or_cnt[T] += 1
                    or_bits[i] = om
                    du_bits[i] = dm

                for cfg in CONFIGS:
                    kf, oe = cfg
                    kept_set = {i for i in range(n) if uniq[i][3] < kf or (uniq[i][3] - kf) % oe == 0}
                    nk = len(kept_set)
                    base_sigs = baseline_seen_sigs[kf]
                    for ti, T in enumerate(T_LIST_NS):
                        bit = 1 << ti
                        for rl, bits in (("or", or_bits), ("dur", du_bits)):
                            trig_n = 0
                            for i in range(n):
                                if i in kept_set:
                                    continue
                                if bits[i] & bit:
                                    trig_n += 1
                                    extra_ops[(rl, cfg, T)] += 1
                                    extra_body_b[(rl, cfg, T)] += 5 + _vlen((uniq[i][1] + 128) >> 8)
                                    sk = (uniq[i][0], uniq[i][4])
                                    if sk not in base_sigs:
                                        new_sigs[(rl, cfg, T)].add(sk)
                            if trig_n > 0 and nk == 0:
                                r_tot[(rl, cfg, T)] += 1
                                r_sz[(rl, cfg, T, sb)][0] += 1
                                if trig_n < n:
                                    r_mis[(rl, cfg, T)] += 1
                                    r_sz[(rl, cfg, T, sb)][1] += 1
                                else:
                                    r_com[(rl, cfg, T)] += 1
            del raw, rounds

        mib = 1024 * 1024
        results = {}
        for rl in rules:
            rows = []
            for cfg in CONFIGS:
                kf, oe = cfg
                cname = f"kf{kf}_oe{oe}"
                brow = p1_t2[(cname, 10)]
                base_b = brow["total_bytes"]
                base_ops = brow["kept_ops"]
                d = {}
                for T in T_LIST_NS:
                    tk = f"{T // 1_000_000}ms"
                    eo = extra_ops[(rl, cfg, T)]
                    eb_body = extra_body_b[(rl, cfg, T)]
                    n_new_s = len(new_sigs[(rl, cfg, T)])
                    eb_sig = int(round(n_new_s * avg_sig81_b))
                    eb_tot = eb_body + eb_sig
                    tr = r_tot[(rl, cfg, T)]
                    mr = r_mis[(rl, cfg, T)]
                    d[tk] = {
                        "extra_ops": eo,
                        "extra_ops_pct": round(100.0 * eo / base_ops, 2),
                        "extra_body_b": eb_body,
                        "new_sigs_0x81": n_new_s,
                        "extra_sig81_b": eb_sig,
                        "extra_tot_b": eb_tot,
                        "extra_bytes_pct": round(100.0 * eb_tot / base_b, 2),
                        "extra_20k_mib": round((eb_tot / 10.0) * (20000 / 256) / mib, 2),
                        "tot_20k_mib": round(((base_b + eb_tot) / 10.0) * (20000 / 256) / mib, 2),
                        "r_tot": tr, "r_miss": mr, "r_com": r_com[(rl, cfg, T)],
                        "miss_pct": round(100.0 * mr / tr, 2) if tr else 0.0,
                    }
                    if cname in ("kf4_oe5", "kf8_oe5"):
                        d[tk]["by_sz"] = {
                            sb: {
                                "tot": r_sz[(rl, cfg, T, sb)][0],
                                "miss": r_sz[(rl, cfg, T, sb)][1],
                                "pct": round(100.0 * r_sz[(rl, cfg, T, sb)][1] / r_sz[(rl, cfg, T, sb)][0], 2)
                                if r_sz[(rl, cfg, T, sb)][0] else None,
                            }
                            for sb in ("2", "4-8", "16-64", "128-256")
                        }
                rows.append({"c": cname, "base_b": base_b, "base_ops": base_ops, "T": d})
            results[rl] = rows

        # Check dur_only miss check on p2 top_dur_head and top_beg_head
        p2_top_chk = {}
        for k in ("top_dur_head", "top_beg_head", "top_dur_iso_head"):
            hits = {}
            for T in T_LIST_NS:
                h_d = sum(1 for it in p2[k] if it["dur_ms"] > max(3.0 * it["med_dur_ms"], T / 1e6))
                h_g = sum(1 for it in p2[k] if it["gap_ms"] is not None and it["med_gap_ms"] is not None and it["med_gap_ms"] >= 0 and it["gap_ms"] > max(3.0 * it["med_gap_ms"], T / 1e6))
                hits[f"{T // 1_000_000}ms"] = {"n": len(p2[k]), "dur_hit": h_d, "gap_hit": h_g}
            p2_top_chk[k] = hits

        out = {
            "wall_s": round(time.perf_counter() - t0, 2),
            "avg_sig81_b": round(avg_sig81_b, 2),
            "total_sigs_seen": len(all_seen_sigs),
            "base_sigs_kf4": len(baseline_seen_sigs[4]),
            "base_sigs_kf8": len(baseline_seen_sigs[8]),
            "all_or_cnt": {f"{T // 1_000_000}ms": all_or_cnt[T] for T in T_LIST_NS},
            "all_dur_only_cnt": {f"{T // 1_000_000}ms": all_dur_only_cnt[T] for T in T_LIST_NS},
            "gap_ge_ms_cnt": {str(g): gap_gt[g] for g in sorted(gap_gt)},
            "dur_ge_ms_cnt": {str(g): dur_gt[g] for g in sorted(dur_gt)},
            "mean_dur_by_k_mod4_ms": [round((k_mod4_sum[i] / k_mod4_cnt[i]) / 1e6, 3) for i in range(4)],
            "mean_dur_by_k_mod5_ms": [round((k_mod5_sum[i] / k_mod5_cnt[i]) / 1e6, 3) for i in range(5)],
            "p2_top_chk": p2_top_chk,
            "rules": results,
        }
        (work_dir / "part2_fix_summary.json").write_text(json.dumps(out, ensure_ascii=True, indent=1), encoding="utf-8")
        sys.stdout.write(json.dumps(out, ensure_ascii=True) + "\n")
        return 0
    except Exception as exc:
        import traceback
        sys.stdout.write(json.dumps({
            "error": type(exc).__name__, "detail": str(exc)[:400],
            "tb": traceback.format_exc()[-1000:],
        }, ensure_ascii=True) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
