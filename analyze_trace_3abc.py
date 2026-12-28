import json
import os
import re
from pathlib import Path


def clean(s: str) -> str:
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s.replace("\r\n", "\n").replace("\r", "\n"))


def pct(vals, p):
    if not vals:
        return None
    s = sorted(vals)
    idx = p * (len(s) - 1)
    lo = int(idx)
    hi = min(lo + 1, len(s) - 1)
    frac = idx - lo
    return s[lo] * (1.0 - frac) + s[hi] * frac


def fmt_stats(vals):
    if not vals:
        return "N/A"
    return (
        f"n={len(vals)} min={min(vals):.2f} p50={pct(vals, 0.5):.2f} "
        f"p95={pct(vals, 0.95):.2f} max={max(vals):.2f} spread={max(vals)-min(vals):.2f}"
    )


def inspect_cluster_summary(path: Path):
    print(f"\n=== CLUSTER_SUMMARY: {path} ===")
    data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    if isinstance(data, dict):
        print("TOP_KEYS:", list(data.keys())[:30])
        # Find per-rank list
        ranks = None
        for k in ("ranks", "per_rank", "rank_summaries", "workers", "profiles"):
            if k in data and isinstance(data[k], list) and data[k]:
                ranks = data[k]
                print(f"RANK_LIST_KEY={k} len={len(ranks)}")
                break
        if ranks is None:
            for k, v in data.items():
                if isinstance(v, list) and len(v) >= 8 and isinstance(v[0], dict):
                    ranks = v
                    print(f"RANK_LIST_KEY={k} len={len(ranks)}")
                    break
        if ranks is not None and isinstance(ranks[0], dict):
            print("SAMPLE_RANK_KEYS:", sorted(ranks[0].keys())[:60])
            # Extract numeric fields matching db0 / plan / tx / rx / end / scan / start
            interesting = [
                k for k in sorted(ranks[0].keys())
                if any(tok in k.lower() for tok in ("db0", "doorbell", "plan", "scan", "xready", "dend", "dispatch", "arrive", "rx", "tx", "start", "end", "first"))
            ]
            for k in interesting[:40]:
                vals = []
                for r in ranks:
                    v = r.get(k)
                    if isinstance(v, (int, float)):
                        vals.append(float(v))
                if vals:
                    print(f"  {k}: {fmt_stats(vals)}")
            # Also check nested dicts inside ranks[0]
            for k, v in ranks[0].items():
                if isinstance(v, dict):
                    sub_keys = sorted(v.keys())
                    print(f"  NESTED[{k}]: {sub_keys[:25]}")
                    for sk in sub_keys:
                        if any(tok in sk.lower() for tok in ("db0", "doorbell", "plan", "scan", "xready", "dend", "arrive", "first", "start", "end")):
                            vals = []
                            for r in ranks:
                                sv = (r.get(k) or {}).get(sk)
                                if isinstance(sv, (int, float)):
                                    vals.append(float(sv))
                            if vals:
                                print(f"    {k}.{sk}: {fmt_stats(vals)}")
        else:
            # Print compact summary of dict keys
            for k, v in data.items():
                if isinstance(v, (int, float, str)):
                    print(f"  {k}: {v}")
                elif isinstance(v, dict) and len(v) <= 15:
                    print(f"  {k}: {v}")


def inspect_chrome_trace(path: Path):
    print(f"\n=== CHROME_TRACE: {path} ===")
    data = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    events = data.get("traceEvents", data) if isinstance(data, dict) else data
    if not isinstance(events, list):
        print("NOT A LIST")
        return
    print(f"TOTAL_EVENTS: {len(events)}")
    by_name = {}
    for ev in events:
        if not isinstance(ev, dict):
            continue
        ph = ev.get("ph")
        if ph not in ("X", "i", "B", "E"):
            continue
        name = str(ev.get("name", ""))
        by_name.setdefault(name, []).append(ev)

    print("EVENT_NAME_COUNTS:")
    for n in sorted(by_name.keys()):
        evs = by_name[n]
        ts_list = [float(e["ts"]) for e in evs if "ts" in e]
        dur_list = [float(e["dur"]) for e in evs if "dur" in e]
        if any(tok in n.lower() for tok in ("db", "doorbell", "plan", "scan", "arrive", "copy", "xready", "tx", "rx", "e0", "send", "recv", "w1", "pool", "dispatch", "wait", "poll", "meta", "ticket")):
            ts_s = f"ts=[{min(ts_list):.2f}..{max(ts_list):.2f}]" if ts_list else ""
            dur_s = f"dur_p50={pct(dur_list, 0.5):.2f} dur=[{min(dur_list):.2f}..{max(dur_list):.2f}]" if dur_list else ""
            print(f"  {n:34s} cnt={len(evs):4d} {ts_s} {dur_s}")

    # Detailed dump of earliest events for doorbell/e0 and plan/arrive
    for label, preds in [
        ("DOORBELL_OR_SEND_E0", lambda n: any(t in n.lower() for t in ("doorbell", "db0", "send_e0", "sendwqe", "tx_send", "post"))),
        ("RECV_PLAN_OR_ARRIVE", lambda n: any(t in n.lower() for t in ("plan", "arrive", "recv_meta", "ticket", "chunk"))),
    ]:
        matched = []
        for n, evs in by_name.items():
            if preds(n):
                for e in evs:
                    if "ts" in e:
                        matched.append((float(e["ts"]), float(e.get("dur", 0.0)), n, e.get("pid"), e.get("tid"), e.get("args")))
        matched.sort(key=lambda x: x[0])
        if matched:
            print(f"  [{label}] earliest 12 (of {len(matched)}):")
            for ts, dur, n, pid, tid, args in matched[:12]:
                a_s = str(args)[:90] if args else ""
                print(f"    ts={ts:8.2f} dur={dur:6.2f} end={ts+dur:8.2f} name={n} pid={pid} tid={tid} args={a_s}")
            # Group by tid/pid for first occurrence per core (e.g. e0 doorbell per TX core)
            first_per_tid = {}
            for ts, dur, n, pid, tid, args in matched:
                key = (n, pid, tid)
                if key not in first_per_tid:
                    first_per_tid[key] = (ts, dur)
            # Group by event name
            by_n_first = {}
            for (n, pid, tid), (ts, dur) in first_per_tid.items():
                by_n_first.setdefault(n, []).append((ts, dur))
            for n, pairs in sorted(by_n_first.items()):
                if len(pairs) >= 2:
                    tss = [p[0] for p in pairs]
                    durs = [p[1] for p in pairs]
                    ends = [p[0] + p[1] for p in pairs]
                    print(f"    PER_CORE_FIRST[{n}]: ts({fmt_stats(tss)}) | dur({fmt_stats(durs)}) | end({fmt_stats(ends)})")


def main() -> int:
    dl = Path(r"C:\Users\z00813871\Downloads")
    dk = Path(r"C:\Users\z00813871\Desktop")

    print("=== CHECK_EXISTING_FILES ===")
    targets = [
        dl / "20261224_160642_dc32_fused_64p_b5poll_5b4c4a4",
        dl / "20261224_164612_dc32_fused_64p_t0dma_6f4114f_retest",
        dl / "20261224_163407_dc32_fused_64p_t0dma_6f4114f",
        dk / "T1024_rank0000_trace_e43a_M0_wt_bal_cc195b3.json",
        dk / "full5_chrome_trace_rank0_f0_wt_share_40bfb1a.json",
    ]
    for t in targets:
        print(f"  {t} : exists={t.exists()}")
        if t.is_dir():
            files = sorted(p.name for p in t.iterdir())
            print(f"    files: {files[:20]}")

    # Also check if any 8c5164f or single-op cluster summary exists in Downloads/Desktop
    for root in (dl, dk):
        if root.is_dir():
            hits = [p.name for p in root.iterdir() if any(k in p.name.lower() for k in ("8c5164f", "cc195b3", "dispatch", "5b4c4a4", "6f4114f"))]
            print(f"MATCHES in {root}: {sorted(hits)[:25]}")

    for d in [
        dl / "20261224_160642_dc32_fused_64p_b5poll_5b4c4a4",
        dl / "20261224_164612_dc32_fused_64p_t0dma_6f4114f_retest",
    ]:
        cs = d / "profile_cluster_summary.json"
        if cs.is_file():
            inspect_cluster_summary(cs)

    for tr in [
        dk / "T1024_rank0000_trace_e43a_M0_wt_bal_cc195b3.json",
        dl / "20261224_160642_dc32_fused_64p_b5poll_5b4c4a4" / "chrome_trace_rank0_rank0.json",
        dl / "20261224_164612_dc32_fused_64p_t0dma_6f4114f_retest" / "chrome_trace_rank0_rank0.json",
        dk / "full5_chrome_trace_rank0_f0_wt_share_40bfb1a.json",
    ]:
        if tr.is_file():
            inspect_chrome_trace(tr)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
