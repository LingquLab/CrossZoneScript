#!/usr/bin/env python3
"""Read-only collector for v0.2.11 drill:
1) Exp 3 full 18-combo replay across all real 32P datasets (F1, F2, Exp1-r6, Exp2-r2, Exp2-31634) + UT if src present.
2) Exp 1-r6 per-layer stats, server map, smat, and analyze-hccl numeric excerpts across seg 0/1/2.
3) Exp 2-r2 seg 0..3 compact digest (analyze-link, skew, smat_32p_us).
4) Exp 4 seg 0..4 compact digest (steps, bin_bytes, sampled_out, link_summary, dyn_events).
5) Read-only cluster idle/leftover/tmp_link check across all workers.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

REMOTE = r'''#!/usr/bin/env python3
import concurrent.futures
import importlib.util
import io
import json
import os
import shlex
import subprocess
import sys
import types
import unittest
from pathlib import Path

cfg = json.loads(sys.argv[1])
ov_root = Path(cfg["ov_root"])
if cfg.get("whl_path") and not (ov_root / "tilexr_straggler").is_dir():
    ov_root.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, "-m", "pip", "install", "--no-deps", "--quiet", "--target", str(ov_root), cfg["whl_path"]], check=True)
if str(ov_root) not in sys.path:
    sys.path.insert(0, str(ov_root))

import tilexr_straggler.link_analysis as la
from tilexr_straggler.link_analysis import _layer_edges_and_skew, _percentile, _server_matrix
from tilexr_straggler.link_topology import LAYER_32P, LinkDomainPlan

_ORIG_SLOW = la._slow_edges
_ORIG_ADB = la.analyze_domain_batch

def _mk_slow(q):
    def _p(edges, *, slow_ratio, min_excess_ns, ref_owd_ns=None):
        if not edges:
            return [], 0.0, False
        base = _percentile(list(edges.values()), q)
        if ref_owd_ns is not None and base > max(ref_owd_ns * slow_ratio, ref_owd_ns + min_excess_ns):
            base = ref_owd_ns
        th = max(base * slow_ratio, base + min_excess_ns)
        slow = [(s, d, v) for (s, d), v in edges.items() if v > th]
        return slow, base, len(slow) >= max(1, int(0.6 * len(edges)))
    return _p

def _load_bundle(sd: Path):
    files = sorted(sd.glob("host_*.link_summary.json"))
    if not files:
        return None
    meta, ranks = None, []
    for f in files:
        d = json.loads(f.read_text(encoding="utf-8"))
        if meta is None and d.get("format") == "host_bundle":
            meta = d
        ranks.extend(d.get("ranks") or [])
    if meta is None:
        return None
    plan = LinkDomainPlan(
        str(meta.get("pod", "local")), int(meta.get("domain_id", 0)), 0, int(meta["domain_size"]),
        tuple(int(r) for r in meta["domain_global_ranks"]),
        tuple(str(h) for h in meta["server_of_domain_rank"]),
        tuple(str(c) for c in meta["chassis_of_domain_rank"]),
        (), (),
    )
    return plan, ranks, meta

def _find_segs(cap: Path):
    sr = cap / "segments"
    if not sr.is_dir():
        return []
    out = []
    for ident in sorted(sr.iterdir()):
        if ident.is_dir():
            for sd in sorted(ident.iterdir()):
                if sd.is_dir() and (sd / "segment.json").is_file():
                    out.append(sd)
    return out

def _load_meta_steps(mp: Path, prefix: str, only_steps=None):
    if not mp.is_dir():
        return []
    recs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(mp.glob("rank*.json"))]
    if not recs:
        return []
    r0 = next((r for r in recs if r.get("domain_rank") == 0), recs[0])
    p = r0.get("plan")
    if not p:
        return []
    plan = LinkDomainPlan(
        p["pod"], p["domain_id"], 0, p["domain_size"],
        tuple(p["domain_global_ranks"]), tuple(p["server_of_dr"]), tuple(p["chassis_of_dr"]),
        (), (),
    )
    by_st = {}
    for r in recs:
        for s in r.get("summaries", []):
            if only_steps is None or s.get("step") in only_steps:
                by_st.setdefault((s.get("step"), s.get("tier"), s.get("cmd_id")), []).append(s)
    return [(f"{prefix}_s{st}_{ti}", "healthy", plan, reps) for (st, ti, _), reps in sorted(by_st.items(), key=lambda x: (x[0][0] or 0, str(x[0][1])))]

def _layer_stats(ranks, srvs):
    meta, ebl, skew = _layer_edges_and_skew(ranks)
    out = {}
    for lid, m in sorted(meta.items()):
        kind = m["layer_kind"]
        vals = sorted(ebl[lid].values())
        if not vals:
            continue
        p25 = _percentile(vals, 0.25)
        med = _percentile(vals, 0.50)
        p75 = _percentile(vals, 0.75)
        p95 = _percentile(vals, 0.95)
        sk_vals = [abs(v) for v in skew.get(lid, {}).values()]
        th = max(p25 * 1.35, p25 + 200_000.0)
        out[kind] = {
            "n": len(vals),
            "min_us": round(vals[0] / 1e3, 1),
            "p25_us": round(p25 / 1e3, 1),
            "med_us": round(med / 1e3, 1),
            "p75_us": round(p75 / 1e3, 1),
            "p95_us": round(p95 / 1e3, 1),
            "max_us": round(vals[-1] / 1e3, 1),
            "skew_max_us": round((max(sk_vals) if sk_vals else 0.0) / 1e3, 1),
            "slow_n": sum(1 for v in vals if v > th),
        }
    lid32 = next((l for l, m in meta.items() if m["layer_kind"] == LAYER_32P), None)
    smat = None
    if lid32 is not None and srvs:
        sm = _server_matrix(ebl[lid32], srvs)
        smat = {f"{s[:8]}->{d[:8]}": round(v / 1e3, 1) for (s, d), v in sorted(sm.items())}
    return out, smat

# Discover F1/F2 under final_root
final_root = Path(cfg["final_root"])
drill_root = Path(cfg["drill_root"])
datasets = []
for pat, name, exp_map in (
    ("F1*", "F1_core3", {}),
    ("F2*", "F2_full7", {}),
):
    for d in sorted(final_root.glob(pat)):
        if (d / "capture").is_dir():
            for sd in _find_segs(d / "capture"):
                ld = _load_bundle(sd)
                if ld is not None:
                    datasets.append((f"{name}_{sd.name}", exp_map.get(sd.name, "healthy"), ld[0], ld[1]))
        if (d / "meta").is_dir():
            datasets.extend(_load_meta_steps(d / "meta", f"{name}_meta", {6, 11}))

for nm, exp_map in (
    ("exp1-r6", {"00000000": "healthy", "00000001": "hog_w01", "00000002": "healthy"}),
    ("exp2-r2", {"00000000": "healthy", "00000001": "skew", "00000002": "skew", "00000003": "healthy"}),
    ("exp2", {"00000000": "healthy", "00000001": "healthy", "00000002": "skew", "00000003": "healthy"}),
):
    cap = drill_root / nm / "capture"
    if cap.is_dir():
        for sd in _find_segs(cap):
            ld = _load_bundle(sd)
            if ld is not None:
                datasets.append((f"{nm}_{sd.name}", exp_map.get(sd.name, "healthy"), ld[0], ld[1]))

# Optional UT discovery
src_cands = [Path(p) for p in cfg.get("src_candidates", [])]
src_root = next((p for p in src_cands if (p / "tests/diagnostics/integration/test_link_analysis.py").is_file()), None)
tmod = None
if src_root is not None:
    if str(src_root) not in sys.path:
        sys.path.insert(0, str(src_root))
    for k in list(sys.modules):
        if k == "tests" or k.startswith("tests."):
            del sys.modules[k]
    _t = types.ModuleType("tests"); _t.__path__ = [str(src_root / "tests")]; sys.modules["tests"] = _t
    _d = types.ModuleType("tests.diagnostics"); _d.__path__ = [str(src_root / "tests/diagnostics")]; sys.modules["tests.diagnostics"] = _d
    _i = types.ModuleType("tests.diagnostics.integration"); _i.__path__ = [str(src_root / "tests/diagnostics/integration")]; sys.modules["tests.diagnostics.integration"] = _i
    spec = importlib.util.spec_from_file_location("tests.diagnostics.integration.test_link_analysis", str(src_root / "tests/diagnostics/integration/test_link_analysis.py"))
    tmod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tmod)

# Run Exp 3 grid
grid = []
for bname, q in (("p25", 0.25), ("p50", 0.50)):
    for ratio in (1.35, 1.45, 1.50):
        for ex in (200_000.0, 300_000.0, 500_000.0):
            la._slow_edges = _mk_slow(q)
            la.analyze_domain_batch = _ORIG_ADB
            hfp, sfp, hok, htot = 0, 0, 0, 0
            bad = []
            hdet = ""
            try:
                for nm, exp, plan, reps in datasets:
                    v = _ORIG_ADB(plan, reps, slow_ratio=ratio, min_excess_ns=ex)
                    if exp == "healthy" and not v["healthy"]:
                        hfp += 1
                        bad.append(f"{nm}:{v['fault_class']}:{v['evidence'].get('slow_pairs')}")
                    elif exp == "skew" and (not v["healthy"]) and v["fault_class"] != "host_launch_skew":
                        sfp += 1
                        bad.append(f"{nm}:{v['fault_class']}")
                    elif exp == "hog_w01":
                        htot += 1
                        if (not v["healthy"]) and v["fault_class"] != "host_launch_skew":
                            hok += 1
                        hdet = f"{v['fault_class']}:sp={v['evidence'].get('slow_pairs')}:n_sus={len(v.get('suspects') or [])}"
            finally:
                la._slow_edges = _ORIG_SLOW
                la.analyze_domain_batch = _ORIG_ADB
            ut_str = "na"
            if tmod is not None:
                def _wa(dp, rr, *, slow_ratio=ratio, min_excess_ns=ex, launch_skew_ns=500_000.0):
                    return _ORIG_ADB(dp, rr, slow_ratio=(ratio if slow_ratio == 1.35 else slow_ratio), min_excess_ns=(ex if min_excess_ns == 200_000.0 else min_excess_ns), launch_skew_ns=launch_skew_ns)
                oa = getattr(tmod, "analyze_domain_batch", None)
                la._slow_edges = _mk_slow(q)
                la.analyze_domain_batch = _wa
                if oa is not None:
                    tmod.analyze_domain_batch = _wa
                try:
                    res = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(unittest.defaultTestLoader.loadTestsFromModule(tmod))
                    ut_str = f"{res.testsRun - len(res.failures) - len(res.errors)}/{res.testsRun}"
                finally:
                    la._slow_edges = _ORIG_SLOW
                    la.analyze_domain_batch = _ORIG_ADB
                    if oa is not None:
                        tmod.analyze_domain_batch = oa
            grid.append({"b": bname, "r": ratio, "ex": int(ex // 1000), "hfp": hfp, "sfp": sfp, "hog": f"{hok}/{htot}", "hdet": hdet, "ut": ut_str, "bad": bad[:3]})

# Exp 1-r6 detailed layers + analyze-hccl numeric summary
exp1_detail = {"server_map": {}, "segs": {}}
e1_sum_p = drill_root / "exp1-r6/exp1_summary.json"
e1_hc = {}
if e1_sum_p.is_file():
    e1s = json.loads(e1_sum_p.read_text(encoding="utf-8"))
    for s in e1s.get("segs", []):
        hc = (s.get("analyze_hccl") or {}).get("summary") or {}
        if isinstance(hc, dict):
            compact = {}
            for rk, rv in list(hc.items())[:4]:
                if isinstance(rv, dict):
                    compact[rk] = {k: (round(v / 1e3, 1) if isinstance(v, (int, float)) and k.endswith("_ns") else v) for k, v in list(rv.items())[:6]}
            # Also extract any allreduce/collective median across all ranks in summary["0"]..["31"]
            e1_hc[s["seg"]] = compact
for sd in _find_segs(drill_root / "exp1-r6/capture"):
    ld = _load_bundle(sd)
    if ld is not None:
        plan, ranks, meta = ld
        if not exp1_detail["server_map"]:
            s_by_idx = {}
            for dr, srv in enumerate(meta["server_of_domain_rank"]):
                s_by_idx.setdefault(dr // 8, srv[:8])
            exp1_detail["server_map"] = s_by_idx
        ls, _ = _layer_stats(ranks, meta["server_of_domain_rank"])
        v = _ORIG_ADB(plan, ranks)
        exp1_detail["segs"][sd.name] = {
            "layers": ls,
            "default_verdict": {"healthy": v["healthy"], "fault_class": v["fault_class"], "evidence": v["evidence"]},
            "hccl_sample": e1_hc.get(sd.name),
        }

# Exp 2-r2 detailed digest
exp2_detail = {}
e2_p = drill_root / "exp2-r2/exp2_summary.json"
if e2_p.is_file():
    e2s = json.loads(e2_p.read_text(encoding="utf-8"))
    exp2_detail["wrapper_r0"] = e2s.get("wrapper_r0")
    exp2_detail["iter_ms"] = e2s.get("iter_ms")
    exp2_detail["segs"] = []
    for sd in _find_segs(drill_root / "exp2-r2/capture"):
        ld = _load_bundle(sd)
        if ld is not None:
            plan, ranks, meta = ld
            ls, _ = _layer_stats(ranks, meta["server_of_domain_rank"])
            v = _ORIG_ADB(plan, ranks)
            exp2_detail["segs"].append({"seg": sd.name, "layers": ls, "verdict": {"healthy": v["healthy"], "fault_class": v["fault_class"]}})

# Exp 4 exact seg metadata digest
exp4_detail = {"segs": []}
e4_p = drill_root / "exp4/exp4_summary.json"
if e4_p.is_file():
    e4s = json.loads(e4_p.read_text(encoding="utf-8"))
    exp4_detail["wrapper_r0"] = e4s.get("wrapper_r0")
    exp4_detail["trig_events"] = e4s.get("trig_events")
for sd in _find_segs(drill_root / "exp4/capture"):
    sj = json.loads((sd / "segment.json").read_text(encoding="utf-8"))
    bins = sum(p.stat().st_size for p in sd.glob("*.bin"))
    lsums = sorted(sd.glob("host_*.link_summary.json"))
    ls0 = json.loads(lsums[0].read_text(encoding="utf-8")) if lsums else None
    exp4_detail["segs"].append({
        "seg": sd.name,
        "steps": sj.get("steps"),
        "sampling": sj.get("sampling"),
        "bin_bytes": bins,
        "sampled_out": sj.get("sampled_out"),
        "dropped": sj.get("dropped"),
        "n_lsums": len(lsums),
        "ls_tier": ls0.get("tier") if ls0 else None,
        "ls_cmd_id": ls0.get("cmd_id") if ls0 else None,
        "ls_gen": ls0.get("calibration_generation") if ls0 else None,
        "ls_layers": ls0.get("executed_layers") if ls0 else None,
    })

# Cluster read-only idle check
vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
def ssh(ip, cmd):
    return ["ssh","-F","none","-T","-i","/root/.ssh/id_rsa","-p","2222","-o","StrictHostKeyChecking=no","-o","UserKnownHostsFile=/dev/null","-o","BatchMode=yes","-o","ConnectTimeout=8","-o","LogLevel=ERROR",f"root@{ip}",cmd]
chk_code = (
    "import json, os, subprocess\nfrom pathlib import Path\n"
    "smi=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10).stdout\n"
    "idle=sum(1 for l in smi.splitlines() if 'No running processes found in NPU' in l)\n"
    "me=os.getpid(); left=[]\n"
    "for pid in os.listdir('/proc'):\n"
    "  if not pid.isdigit() or int(pid)==me: continue\n"
    "  try: c=open(f'/proc/{pid}/cmdline','rb').read().replace(b'\\x00',b' ').decode('utf-8','replace')\n"
    "  except OSError: continue\n"
    "  if any(k in c for k in ('pretrain_omni','torchrun','txr_hog_')): left.append(int(pid))\n"
    "tl=sum(1 for r in Path('/tmp').glob('tilexr-link-*') for p in r.rglob('*') if p.is_file())\n"
    "print('BC'); print(json.dumps({'idle':idle,'left':left,'tl':tl})); print('EC')\n"
)
def _chk(idx):
    av = ["python3", "-B", "-"] if idx == 0 else ssh(vc[idx], "python3 -B -")
    r = subprocess.run(av, input=chk_code, capture_output=True, text=True, timeout=15)
    so = (r.stdout or "").replace("\r", "")
    if "BC\n" in so and "\nEC" in so:
        return str(idx), json.loads(so.split("BC\n", 1)[1].split("\nEC", 1)[0].strip())
    return str(idx), {"rc": r.returncode}
with concurrent.futures.ThreadPoolExecutor(max_workers=len(vc)) as ex:
    cluster_idle = dict(ex.map(_chk, range(len(vc))))

print("BFC")
print(json.dumps({
    "n_datasets": len(datasets),
    "datasets": [[n, e] for n, e, _, _ in datasets],
    "ut_src_found": str(src_root) if src_root else None,
    "grid": grid,
    "exp1_detail": exp1_detail,
    "exp2_detail": exp2_detail,
    "exp4_detail": exp4_detail,
    "cluster_idle": cluster_idle,
}))
print("EFC")
'''


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--args-file", required=True)
    args = json.loads(Path(ap.parse_args().args_file).read_text(encoding="utf-8"))
    ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
    opts = [
        "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
        "-o", "LogLevel=ERROR",
    ]
    py_bin = args["python_bin"]
    r = subprocess.run(
        [ssh_bin, *opts, f"root@{args['entry_host']}", f"{py_bin} -B - {shlex.quote(json.dumps(args['remote_cfg']))}"],
        input=REMOTE.encode("utf-8"), capture_output=True, timeout=180, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BFC\n" in so and "\nEFC" in so:
        sys.stdout.write(so.split("BFC\n", 1)[1].split("\nEFC", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": r.stderr.decode("utf-8", "replace")[-260:]}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
