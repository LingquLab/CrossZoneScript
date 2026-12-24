import argparse
import base64
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ablation_runner as ar


REMOTE_PY = r"""
import glob, json, os, statistics, sys

dirs = json.loads(sys.argv[1])

def stats(vals):
    if not vals:
        return {"n": 0}
    sv = sorted(vals)
    n = len(sv)
    def pct(p):
        idx = min(n - 1, max(0, int(round((p / 100.0) * (n - 1)))))
        return round(sv[idx], 3)
    return {
        "n": n,
        "min": round(sv[0], 3),
        "p10": pct(10),
        "p50": round(statistics.median(sv), 3),
        "mean": round(sum(sv) / n, 3),
        "p90": pct(90),
        "p95": pct(95),
        "max": round(sv[-1], 3),
    }

out = {}
for label, pdir in dirs.items():
    item = {"dir": pdir, "files": sorted(os.listdir(pdir)) if os.path.isdir(pdir) else []}
    csum_path = os.path.join(pdir, "profile_cluster_summary.json")
    if os.path.isfile(csum_path):
        cs = json.load(open(csum_path))
        ranks = cs.get("ranks", [])
        n_r = len(ranks)
        overlap_ranks = [r["rank"] for r in ranks if r.get("c_first_reduce_us", 1e9) < r.get("g_end_us", 0)]
        min_gap_g_to_red = min((r.get("c_first_reduce_us", 0) - r.get("g_end_us", 0) for r in ranks), default=None)
        max_gap_g_to_red = max((r.get("c_first_reduce_us", 0) - r.get("g_end_us", 0) for r in ranks), default=None)
        def rmean(k):
            vs = [r[k] for r in ranks if k in r]
            return round(sum(vs) / len(vs), 3) if vs else None
        item["cluster"] = {
            "n_ranks": n_r,
            "overlap_g_and_cred_ranks": overlap_ranks,
            "min_cred_minus_gend_us": round(min_gap_g_to_red, 3) if min_gap_g_to_red is not None else None,
            "max_cred_minus_gend_us": round(max_gap_g_to_red, 3) if max_gap_g_to_red is not None else None,
            "means": {k: rmean(k) for k in [
                "total_wall_us", "d_end_us", "w_end_us", "g_end_us", "s_end_us",
                "g_busy_mean_us", "g_gmm1_mean_us", "g_gmm2_mean_us", "g_shared_mean_us",
                "c_first_send_us", "c_data_done_us", "c_notify_done_us", "c_first_reduce_us", "c_reduce_done_us", "c_end_us"
            ]},
        }
    traces = {}
    for tf in sorted(glob.glob(os.path.join(pdir, "chrome_trace_*.json"))):
        tname = os.path.basename(tf)
        data = json.load(open(tf))
        evs = data.get("traceEvents", [])
        g_evs = [e for e in evs if e.get("cat") == "G" and e.get("ph") == "X"]
        c_send = [e for e in evs if e.get("cat") == "C" and e.get("name") == "C_SendData"]
        c_red = [e for e in evs if e.get("cat") == "C" and e.get("name") == "C_Reduce"]
        w_env = [e for e in evs if e.get("cat") == "W_Weights" and e.get("name") == "pool_envelope"]
        g_env = [e for e in evs if e.get("cat") == "G_GMM" and e.get("name") == "pool_envelope"]

        g_start = min((e["ts"] for e in g_evs), default=0.0)
        g_end = max((e["ts"] + e["dur"] for e in g_env), default=max((e["ts"] + e["dur"] for e in g_evs), default=0.0))
        w_end = max((e["ts"] + e["dur"] for e in w_env), default=0.0)
        cs_s = min((e["ts"] for e in c_send), default=1e9)
        cs_e = max((e["ts"] + e["dur"] for e in c_send), default=0.0)
        cr_s = min((e["ts"] for e in c_red), default=1e9)
        cr_e = max((e["ts"] + e["dur"] for e in c_red), default=0.0)

        trec = {
            "spans_us": {
                "g_tile_min_ts": round(g_start, 3),
                "g_end": round(g_end, 3),
                "w_end": round(w_end, 3),
                "c_send": [round(cs_s, 3), round(cs_e, 3)] if c_send else None,
                "c_reduce": [round(cr_s, 3), round(cr_e, 3)] if c_red else None,
                "c_reduce_workers": len(c_red),
            },
            "tiles": {},
            "g_other_counts": {},
        }
        other = {}
        for e in g_evs:
            nm = e["name"]
            if nm not in ("GMM1", "GMM2", "SharedGMM1", "SharedGMM2"):
                other.setdefault(nm, []).append(e["dur"])
        for nm, vs in other.items():
            trec["g_other_counts"][nm] = {"n": len(vs), "sum_us": round(sum(vs), 2), "mean_us": round(sum(vs)/len(vs), 3)}

        buckets = [(0, 200), (200, 400), (400, 600), (600, 800), (800, 1200)]
        for kind in ("GMM1", "GMM2", "SharedGMM1", "SharedGMM2"):
            ke = [e for e in g_evs if e["name"] == kind]
            if not ke:
                continue
            all_d = [e["dur"] for e in ke]
            ov_cred = [e["dur"] for e in ke if c_red and e["ts"] < cr_e and (e["ts"] + e["dur"]) > cr_s]
            ov_csend = [e["dur"] for e in ke if c_send and e["ts"] < cs_e and (e["ts"] + e["dur"]) > cs_s]
            pre_csend = [e["dur"] for e in ke if c_send and (e["ts"] + e["dur"]) <= cs_s]
            pre_wend = [e["dur"] for e in ke if e["ts"] < w_end]
            post_wend = [e["dur"] for e in ke if e["ts"] >= w_end]
            wend_win50 = [e["dur"] for e in ke if e["ts"] < (w_end + 50.0) and (e["ts"] + e["dur"]) > w_end]
            after_wend50 = [e["dur"] for e in ke if e["ts"] >= (w_end + 50.0)]
            last100 = [e["dur"] for e in ke if (e["ts"] + e["dur"]) >= (g_end - 100.0)]
            bstats = {}
            for lo, hi in buckets:
                bv = [e["dur"] for e in ke if lo <= e["ts"] < hi]
                if bv:
                    bstats[f"{lo}_{hi}"] = stats(bv)
            trec["tiles"][kind] = {
                "all": stats(all_d),
                "overlap_c_reduce": stats(ov_cred),
                "pre_c_send": stats(pre_csend),
                "overlap_c_send": stats(ov_csend),
                "pre_w_end": stats(pre_wend),
                "post_w_end": stats(post_wend),
                "w_end_to_plus50us": stats(wend_win50),
                "after_w_end_plus50us": stats(after_wend50),
                "last_100us_before_gend": stats(last100),
                "by_ts_bucket": bstats,
            }
        traces[tname] = trec
    item["traces"] = traces
    out[label] = item

print(json.dumps(out, indent=2))
"""


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    ma_script = ar.find_ma_script()
    job_file = Path(args["job_file"])
    worker = args.get("worker", "worker-2")
    dirs_json = json.dumps(args["dirs"])
    b64_py = base64.b64encode(REMOTE_PY.encode("utf-8")).decode("ascii")
    b64_arg = base64.b64encode(dirs_json.encode("utf-8")).decode("ascii")
    cmd = (
        f"python3 -c \"import base64, subprocess, sys; "
        f"code=base64.b64decode('{b64_py}').decode(); "
        f"arg=base64.b64decode('{b64_arg}').decode(); "
        f"r=subprocess.run([sys.executable, '-c', code, arg], text=True, capture_output=True); "
        f"sys.stdout.write(r.stdout); sys.stderr.write(r.stderr); sys.exit(r.returncode)\""
    )
    rc, d = ar.ma_exec(ma_script, job_file, worker, cmd, timeout=120)
    if rc != 0:
        sys.stderr.write(json.dumps({"rc": rc, "detail": d}, ensure_ascii=False))
        sys.exit(1)
    w0 = d["workers"][0] if isinstance(d, dict) and d.get("workers") else d
    w_out = (w0.get("stdout") or "") if isinstance(w0, dict) else str(w0)
    idx = w_out.find("{")
    if idx >= 0:
        print(w_out[idx:])
    else:
        print(w_out)


if __name__ == "__main__":
    main()
