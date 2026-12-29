#!/usr/bin/env python3
"""Read-only Experiment 3 offline replay: sweep smat baseline {p25,p50} x slow_ratio {1.35,1.45,1.50} x min_excess_ns {200k,300k,500k}.

Runs against real 32P host_bundle / meta datasets AND all 13 synthetic tests in test_link_analysis.py
without modifying TileXR repository source.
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

REMOTE_REPLAY = r'''#!/usr/bin/env python3
import importlib.util
import json
import sys
import types
import unittest
from pathlib import Path

cfg = json.loads(sys.argv[1])
src_root = Path(cfg["src_root"]) if cfg.get("src_root") else None
ov_root = Path(cfg["ov_root"]) if cfg.get("ov_root") else None
if cfg.get("whl_path") and ov_root is not None and not (ov_root / "tilexr_straggler").is_dir():
    import subprocess
    ov_root.mkdir(parents=True, exist_ok=True)
    subprocess.run([sys.executable, "-m", "pip", "install", "--no-deps", "--quiet", "--target", str(ov_root), cfg["whl_path"]], check=True)
for p in ([str(ov_root)] if ov_root else []) + ([str(src_root)] if src_root else []):
    if p not in sys.path:
        sys.path.insert(0, p)

import tilexr_straggler.link_analysis as la
from tilexr_straggler.link_topology import LinkDomainPlan

_ORIG_SLOW_EDGES = la._slow_edges
_ORIG_ANALYZE = la.analyze_domain_batch

def _make_patched_slow(q):
    def _patched_slow(edges, *, slow_ratio, min_excess_ns, ref_owd_ns=None):
        if not edges:
            return [], 0.0, False
        vals = list(edges.values())
        base = la._percentile(vals, q)
        if ref_owd_ns is not None and base > max(ref_owd_ns * slow_ratio, ref_owd_ns + min_excess_ns):
            base = ref_owd_ns
        thresh = max(base * slow_ratio, base + min_excess_ns)
        slow = [(s, d, v) for (s, d), v in edges.items() if v > thresh]
        return slow, base, len(slow) >= max(1, int(0.6 * len(edges)))
    return _patched_slow

def _load_bundle_seg(seg_dir: str):
    files = sorted(Path(seg_dir).glob("host_*.link_summary.json"))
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
    return plan, ranks

def _load_meta_steps(meta_dir: str, label_prefix: str):
    mp = Path(meta_dir)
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
            by_st.setdefault((s.get("step"), s.get("tier"), s.get("cmd_id")), []).append(s)
    out = []
    for (step, tier, cmd_id), reps in sorted(by_st.items(), key=lambda x: (x[0][0] or 0, str(x[0][1]))):
        out.append((f"{label_prefix}_s{step}_{tier}", plan, reps))
    return out

def _find_seg_dirs(cap_dir: str):
    sr = Path(cap_dir) / "segments"
    if not sr.is_dir():
        return []
    out = []
    for ident in sorted(sr.iterdir()):
        if ident.is_dir():
            for sd in sorted(ident.iterdir()):
                if sd.is_dir() and list(sd.glob("host_*.link_summary.json")):
                    out.append(sd)
    return out

datasets = []
for ds in cfg["bundle_caps"]:
    for sd in _find_seg_dirs(ds["cap_dir"]):
        loaded = _load_bundle_seg(str(sd))
        if loaded is not None:
            datasets.append((f"{ds['name']}_{sd.name}", ds["expect"], loaded[0], loaded[1]))
for ms in cfg["meta_sources"]:
    for name, plan, reps in _load_meta_steps(ms["meta_dir"], ms["name"]):
        if ms.get("filter_step") is not None and f"_s{ms['filter_step']}_" not in name:
            continue
        datasets.append((name, ms["expect"], plan, reps))

# Load test_link_analysis.py module cleanly if src_root is available
tmod = None
test_path = (src_root / "tests/diagnostics/integration/test_link_analysis.py") if src_root else None
if test_path is not None and test_path.is_file():
    for k in list(sys.modules):
        if k == "tests" or k.startswith("tests."):
            del sys.modules[k]
    _t = types.ModuleType("tests"); _t.__path__ = [str(src_root / "tests")]; sys.modules["tests"] = _t
    _d = types.ModuleType("tests.diagnostics"); _d.__path__ = [str(src_root / "tests/diagnostics")]; sys.modules["tests.diagnostics"] = _d
    _i = types.ModuleType("tests.diagnostics.integration"); _i.__path__ = [str(src_root / "tests/diagnostics/integration")]; sys.modules["tests.diagnostics.integration"] = _i
    spec = importlib.util.spec_from_file_location("tests.diagnostics.integration.test_link_analysis", str(test_path))
    tmod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tmod)

def _run_ut_with(q, ratio, excess):
    if tmod is None:
        return 0, 0, []
    def _wrap_analyze(dp, rr, *, slow_ratio=ratio, min_excess_ns=excess, launch_skew_ns=500_000.0):
        sr = ratio if slow_ratio == 1.35 else slow_ratio
        me = excess if min_excess_ns == 200_000.0 else min_excess_ns
        return _ORIG_ANALYZE(dp, rr, slow_ratio=sr, min_excess_ns=me, launch_skew_ns=launch_skew_ns)

    orig_tmod_adb = getattr(tmod, "analyze_domain_batch", None)
    la._slow_edges = _make_patched_slow(q)
    la.analyze_domain_batch = _wrap_analyze
    if orig_tmod_adb is not None:
        tmod.analyze_domain_batch = _wrap_analyze
    try:
        suite = unittest.defaultTestLoader.loadTestsFromModule(tmod)
        import io
        res = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(suite)
        fails = [str(tc[0]).split()[0] for tc in (res.failures + res.errors)]
        return res.testsRun, len(fails), fails[:4]
    finally:
        la._slow_edges = _ORIG_SLOW_EDGES
        la.analyze_domain_batch = _ORIG_ANALYZE
        if orig_tmod_adb is not None:
            tmod.analyze_domain_batch = orig_tmod_adb

grid = []
for bname, q in (("p25", 0.25), ("p50", 0.50)):
    for ratio in (1.35, 1.45, 1.50):
        for excess in (200_000.0, 300_000.0, 500_000.0):
            la._slow_edges = _make_patched_slow(q)
            la.analyze_domain_batch = _ORIG_ANALYZE
            healthy_fp, skew_phys_fp, hog_ok, hog_tot = 0, 0, 0, 0
            bad_cases = []
            try:
                for nm, exp, plan, reps in datasets:
                    v = _ORIG_ANALYZE(plan, reps, slow_ratio=ratio, min_excess_ns=excess)
                    if exp == "healthy":
                        if not v["healthy"]:
                            healthy_fp += 1
                            bad_cases.append(f"{nm}:{v['fault_class']}:{v['evidence'].get('slow_pairs')}")
                    elif exp == "skew":
                        if (not v["healthy"]) and v["fault_class"] != "host_launch_skew":
                            skew_phys_fp += 1
                            bad_cases.append(f"{nm}:{v['fault_class']}")
                    elif exp == "hog_w01":
                        hog_tot += 1
                        sus = " ".join(str(x) for x in v.get("suspects", []))
                        if (not v["healthy"]) and v["fault_class"] in ("chassis_sfu_or_l2_plane", "server_l1_l2_tx", "server_l1_l2_rx", "server_l1_l2_coupled_isolated"):
                            hog_ok += 1
                        else:
                            bad_cases.append(f"{nm}:{v['fault_class']}:{v['healthy']}")
            finally:
                la._slow_edges = _ORIG_SLOW_EDGES
                la.analyze_domain_batch = _ORIG_ANALYZE
            ut_n, ut_fail_n, ut_fails = _run_ut_with(q, ratio, excess)
            grid.append({
                "base": bname, "ratio": ratio, "excess_us": int(excess // 1000),
                "healthy_fp": healthy_fp, "skew_phys_fp": skew_phys_fp,
                "hog": f"{hog_ok}/{hog_tot}",
                "ut_pass": f"{ut_n - ut_fail_n}/{ut_n}", "ut_fails": ut_fails,
                "bad": bad_cases[:4],
            })

print("BRP")
print(json.dumps({"datasets": [[n, e] for n, e, _, _ in datasets], "grid": grid}))
print("ERP")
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
    user = args.get("peer_user", "root")
    r = subprocess.run(
        [ssh_bin, *opts, f"{user}@{args['entry_host']}", f"{py_bin} -B - {shlex.quote(json.dumps(args['remote_cfg']))}"],
        input=REMOTE_REPLAY.encode("utf-8"), capture_output=True, timeout=180, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BRP\n" in so and "\nERP" in so:
        sys.stdout.write(so.split("BRP\n", 1)[1].split("\nERP", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": r.stderr.decode("utf-8", "replace")[-240:]}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
