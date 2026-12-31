#!/usr/bin/env python3
"""Pure-CPU collector for completed v0.2.14 Case 3A (64P PanGu on SFS) + Step 2.3 flat v0.2.13 compat + post idle/tmp check."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import shlex
import shutil
import statistics
import struct
import subprocess
import sys
import tarfile
import warnings

warnings.simplefilter("ignore")
CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

REMOTE_PY = r'''#!/usr/bin/env python3
import concurrent.futures, json, os, re, shlex, statistics, struct, subprocess, sys, tarfile
from pathlib import Path

ITER_RE = re.compile(r"iteration\s+(\d+)\s*/\s*(\d+)")

def _run_cli(py_bin, cli_args, timeout=240):
    py_dir = str(Path(py_bin).parent)
    cmd = f"export PATH={shlex.quote(py_dir)}:$PATH ASCEND_VISIBLE_DEVICES='' CUDA_VISIBLE_DEVICES=''; tilexr-straggler " + " ".join(shlex.quote(str(a)) for a in cli_args)
    p = subprocess.run(["bash", "-c", cmd], capture_output=True, text=True, timeout=timeout)
    return p.returncode, (p.stdout or ""), (p.stderr or "")

def _safe_json(txt):
    try:
        return json.loads(txt), None
    except Exception as exc:
        return None, f"{type(exc).__name__}:{str(exc)[:80]}"

def _mm(vals, nd=3):
    if not vals: return None
    return {"n": len(vals), "min": round(min(vals), nd), "med": round(statistics.median(vals), nd), "max": round(max(vals), nd)}

def _stats(vals, nd=3):
    if not vals: return None
    return {"n": len(vals), "mean": round(statistics.mean(vals), nd), "median": round(statistics.median(vals), nd), "min": round(min(vals), nd), "max": round(max(vals), nd), "stdev": round(statistics.stdev(vals), nd) if len(vals) > 1 else 0.0}

def _sum_phases(dicts):
    if not dicts: return None
    out = {"n": len(dicts)}
    for k in ("prepare_ms", "write_ms", "bundle_ms", "publish_ms", "pause_ms"):
        vs = [float(d[k]) for d in dicts if isinstance(d.get(k), (int, float))]
        if vs: out[k] = _mm(vs, 3)
    out["skipped_true"] = sum(1 for d in dicts if d.get("skipped") is True)
    out["numbers"] = sorted({d.get("number") for d in dicts if d.get("number") is not None})
    out["effective_lengths"] = sorted({d.get("effective_length") for d in dicts if d.get("effective_length") is not None})
    return out

def _trim_link(obj):
    d0 = obj["domains"][0] if obj.get("domains") else {}
    an = dict(d0.get("analysis") or {})
    ev = an.get("evidence") if isinstance(an.get("evidence"), dict) else {}
    return {
        "status": obj.get("status"), "healthy": obj.get("healthy"),
        "n_domains": len(obj.get("domains") or []), "complete": d0.get("complete"),
        "n_present": len(d0.get("present_ranks") or []), "fault_class": an.get("fault_class"),
        "baseline_mode": ev.get("baseline_mode"), "slow_pairs": ev.get("slow_pairs"),
        "suspects": [str(s)[:8] for s in (an.get("suspects") or [])],
    }

def _probe_hosts(vc_hosts):
    my_host = os.uname().nodename.split(".")[0]
    code = (
        "import json, os, subprocess\nfrom pathlib import Path\n"
        "smi=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10).stdout\n"
        "idle=sum(1 for l in smi.splitlines() if 'No running processes found in NPU' in l)\n"
        "me=os.getpid(); left=[]\n"
        "for pid in os.listdir('/proc'):\n"
        "  if not pid.isdigit() or int(pid)==me: continue\n"
        "  try: c=open(f'/proc/{pid}/cmdline','rb').read().replace(b'\\x00',b' ').decode('utf-8','replace')\n"
        "  except OSError: continue\n"
        "  if any(k in c for k in ('pretrain_omni','torchrun','launch_omni_','txr_case_')): left.append(int(pid))\n"
        "tmp={}\n"
        "for pfx in ('tilexr-probe','tilexr-ctl','tilexr-topo','tilexr-link'):\n"
        "  h=[p.name for p in Path('/tmp').glob(pfx+'*')]\n"
        "  if h: tmp[pfx]=h[:4]\n"
        "print('BP'); print(json.dumps({'idle':idle,'left':len(left),'tmp':tmp})); print('EP')\n"
    )
    def one(it):
        idx, h = it
        av = ["python3", "-B", "-"] if (idx == 0 or h.split(".")[0] == my_host) else ["ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR", f"root@{h}", "python3 -B -"]
        r = subprocess.run(av, input=code, capture_output=True, text=True, timeout=25)
        so = (r.stdout or "").replace("\r", "")
        if "BP\n" in so and "EP" in so:
            return str(idx), {"ok": True, **json.loads(so.split("BP\n", 1)[1].split("EP", 1)[0].strip())}
        return str(idx), {"ok": False, "rc": r.returncode}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(vc_hosts)) as ex:
        return dict(ex.map(one, enumerate(vc_hosts)))

cfg = json.loads(sys.argv[1])
py_bin = cfg["python_bin"]
base_dir = Path(cfg["run_root"])
log_dir, cap_dir, meta_dir = base_dir / "logs", base_dir / "capture", base_dir / "meta"

# 1) Compat replay on flat v0.2.13 Run A
compat = {}
sr_c = Path(cfg["compat_segments_root"])
cs = sorted(sd for ident in sr_c.iterdir() if ident.is_dir() for sd in ident.iterdir() if sd.is_dir() and (sd / "segment.json").is_file())
if len(cs) >= 2:
    sd0, sd1 = cs[0], cs[1]
    rc_s, os_s, es_s = _run_cli(py_bin, ["summarize-segment", str(sd1)], 60)
    rc_l, os_l, es_l = _run_cli(py_bin, ["analyze-link", str(sd1), "--baseline-segment", str(sd0)], 90)
    rc_h, os_h, es_h = _run_cli(py_bin, ["analyze-hccl", str(sd1), "--ranks", "0", "1", "2", "3", "4", "5", "6", "7", "--minimum-ns", "1000000", "--marker-noise-ns", "10000"], 120)
    sj, se = _safe_json(os_s)
    lj, le = _safe_json(os_l)
    hj, he = _safe_json(os_h)
    compat = {
        "summ_rc": rc_s, "summ_err": se or (es_s[-100:] if rc_s else None),
        "summ_seg": sj.get("segment") if isinstance(sj, dict) else None,
        "summ_elapsed_ms": round((sj.get("elapsed_ns") or 0) / 1e6, 2) if isinstance(sj, dict) else None,
        "summ_link_healthy": (sj.get("link_check") or {}).get("healthy") if isinstance(sj, dict) else None,
        "summ_link_domains": len(((sj.get("link_check") or {}).get("domains") or [])) if isinstance(sj, dict) else None,
        "link_rc": rc_l, "link": _trim_link(lj) if isinstance(lj, dict) else le,
        "hccl_rc": rc_h,
        "hccl_status": hj.get("status") if isinstance(hj, dict) else None,
        "hccl_selected_ranks": hj.get("selected_ranks") if isinstance(hj, dict) else None,
        "hccl_missing_clock_ranks": hj.get("missing_clock_ranks") if isinstance(hj, dict) else None,
        "hccl_head": (None if isinstance(hj, dict) else (he + " | " + os_h[:140] + " | " + es_h[-100:])),
    }

# 2) Case 3A logs + meta + bucketed segments
losses, lrs, times = {}, {}, []
loss_node = ""
for nr in range(7, -1, -1):
    lp = log_dir / f"node{nr}.log"
    if not lp.is_file(): continue
    for ln in lp.read_text(encoding="utf-8", errors="replace").splitlines():
        mi = ITER_RE.search(ln)
        if not mi: continue
        it = int(mi.group(1))
        ml = re.search(r"lm loss\s*:\s*([0-9.eE+-]+)", ln) or re.search(r"\bloss\s*:\s*([0-9.eE+-]+)", ln)
        if ml: losses[it] = ml.group(1)
        mr = re.search(r"learning rate\s*:\s*([0-9.eE+-]+)", ln)
        if mr: lrs[it] = mr.group(1)
        mt = re.search(r"elapsed time per iteration \(ms\)\s*:\s*([0-9.eE+-]+)", ln)
        if mt: times.append((it, float(mt.group(1))))
    if losses:
        loss_node = f"node{nr}.log"
        break

envs = [(log_dir / f"env{nr}.txt").read_text(encoding="utf-8").splitlines() if (log_dir / f"env{nr}.txt").is_file() else [] for nr in range(8)]
rfiles = sorted(meta_dir.glob("rank*.json"))
recs = [json.loads(p.read_text(encoding="utf-8")) for p in rfiles]
r0 = next((r for r in recs if r.get("domain_rank") == 0), recs[0] if recs else {})
leaders = [r for r in recs if r.get("is_host_leader")]
by_call, by_seg, by_lr = {}, {}, {}
lfd_dr0, lfd_other = [], []
for r in recs:
    (lfd_dr0 if r.get("domain_rank") == 0 else lfd_other).append(r.get("listen_fd_seen"))
    for c in r.get("batch_calls") or []:
        by_call.setdefault((c.get("step"), c.get("tier"), c.get("seg")), []).append(c)
    for st in r.get("seg_timings") or []:
        if isinstance(st, dict) and st.get("number") is not None:
            by_seg.setdefault(int(st["number"]), []).append(st)
    if r.get("is_host_leader"):
        for ld in r.get("leader_rounds_deltas") or []:
            by_lr.setdefault(int(ld["seg"]), []).append(int(ld["delta"]))
calls = []
for (step, tier, seg), items in sorted(by_call.items(), key=lambda x: x[0][0] or 0):
    rl = [i.get("res") or {} for i in items]
    bw = [float(x["batch_wall_ns"]) / 1e6 for x in rl if isinstance(x.get("batch_wall_ns"), (int, float))]
    calls.append({"step": step, "tier": tier, "seg": seg, "n_ranks": len(items), "status_codes": sorted({x.get("status_code") for x in rl}), "batch_wall_ms": _mm(bw, 3)})

meta_sum = {
    "n_ranks": len(recs), "ts_default_profiles": sorted({str(r.get("ts_default_profile")) for r in recs}),
    "is_two_level_all": all(r.get("is_two_level") is True for r in recs),
    "leader_count": len(leaders), "leader_group_sizes": sorted({r.get("leader_group_size") for r in leaders}),
    "leader_rounds_per_seg": {str(k): sorted(set(v)) for k, v in sorted(by_lr.items())},
    "init_flags_seen": sorted({str(r.get("init_flags_seen")) for r in recs}),
    "listen_fd_dr0": lfd_dr0, "listen_fd_other_all_neg1": bool(lfd_other) and all(x == -1 for x in lfd_other),
    "prime_count_set": sorted({int(r.get("init_prime_count") or 0) for r in recs}),
    "destroy_count_set": sorted({int(r.get("destroy_count") or 0) for r in recs}),
    "destroy_ok_count": sum(1 for r in recs if r.get("destroy_ok") is True),
    "init_prime_ms": _mm([float(r["init_prime_ms"]) for r in recs if isinstance(r.get("init_prime_ms"), (int, float))], 3),
    "destroy_ms": _mm([float(r["destroy_ms"]) for r in recs if isinstance(r.get("destroy_ms"), (int, float))], 3),
    "prime_mem_delta_mib": _mm([float(r["prime_mem_delta_mib"]) for r in recs if isinstance(r.get("prime_mem_delta_mib"), (int, float))], 3),
    "destroy_mem_freed_mib": _mm([float(r["destroy_mem_freed_mib"]) for r in recs if isinstance(r.get("destroy_mem_freed_mib"), (int, float))], 3),
    "plan_layers": r0.get("plan_layers"), "calls": calls,
    "observer_seg_phases": {str(k): _sum_phases(v) for k, v in sorted(by_seg.items())},
    "dyn_events_r0": r0.get("dyn_events"),
}

sroot = cap_dir / "segments"
sdirs = sorted(sd for ident in sroot.iterdir() if ident.is_dir() for sd in ident.iterdir() if sd.is_dir() and (sd / "segment.json").is_file()) if sroot.is_dir() else []
evicted_seg0 = ("00000000" not in [d.name for d in sdirs])
base_seg = next((d for d in sdirs if d.name == "00000001"), sdirs[0] if sdirs else None)
segs = []
for i, sd in enumerate(sdirs):
    sj = json.loads((sd / "segment.json").read_text(encoding="utf-8"))
    flat_tars = sorted(p.name for p in sd.glob("host_*.tar"))
    rank_dirs = sorted(p.name for p in sd.iterdir() if p.name.startswith("rank"))
    tars = sorted(sd.glob("b*/host_*.tar"))
    sums = sorted(sd.glob("b*/host_*.node_summary.json"))
    lsums = sorted(sd.glob("b*/host_*.link_summary.json"))
    bundles = sj.get("bundles") or []
    tar_pat_ok = bool(bundles) and all(bool(re.fullmatch(r"b\d{2}/host_\d{5}\.tar", str(b.get("tar", "")))) for b in bundles)
    dropped = ustar_bad = owd_total = owd_neg = 0
    magics, shifts, cal_lens = set(), set(), set()
    for tp in tars:
        with tarfile.open(tp, "r:") as tf:
            for m in tf.getmembers():
                if not m.isfile(): continue
                if (m.uid, m.gid, m.uname, m.gname) != (0, 0, "", ""): ustar_bad += 1
                raw = tf.extractfile(m).read()
                if m.name.endswith(".bin") and len(raw) >= 64:
                    magics.add(raw[:7].decode("ascii", "replace"))
                    shifts.add(int(struct.unpack_from("<Q", raw, 56)[0]))
                    if raw[-17] == 0x84:
                        dr, _ = struct.unpack_from("<QQ", raw, len(raw) - 16)
                        dropped += dr
                elif m.name.endswith("clock.json"):
                    cj = json.loads(raw.decode("utf-8"))
                    cal_lens.add(len(cj.get("calibrations") or []))
    bundle_ok = None
    link_raw = link_base = None
    if lsums:
        bc = []
        for lp in lsums:
            lo = json.loads(lp.read_text(encoding="utf-8"))
            ranks = lo.get("ranks") or []
            bc.append(lo.get("schema") == "tilexr_link_summary.v1" and lo.get("format") == "host_bundle" and lo.get("complete") is True and len(ranks) == 8)
            for rep in ranks:
                for _, ld in (rep.get("layers") or {}).items():
                    for _, ov in (ld.get("peer_owd_ns") or {}).items():
                        owd_total += 1
                        if float(ov) < 0: owd_neg += 1
        bundle_ok = (len(bc) == 8 and all(bc))
        rc_l, ol, el = _run_cli(py_bin, ["analyze-link", str(sd)], 90)
        lo_j, lo_e = _safe_json(ol)
        link_raw = {"rc": rc_l, **(_trim_link(lo_j) if isinstance(lo_j, dict) else {"err": lo_e or el[-120:]})}
        if base_seg is not None and sd != base_seg and sd.name in ("00000002", "00000003"):
            rc_lb, olb, elb = _run_cli(py_bin, ["analyze-link", str(sd), "--baseline-segment", str(base_seg)], 90)
            lb_j, lb_e = _safe_json(olb)
            link_base = {"rc": rc_lb, **(_trim_link(lb_j) if isinstance(lb_j, dict) else {"err": lb_e or elb[-120:]})}
    summ_out = tgt_out = pf = None
    if sd.name == "00000002":
        rc_s, os_s, es_s = _run_cli(py_bin, ["summarize-segment", str(sd)], 90)
        so, se = _safe_json(os_s)
        if isinstance(so, dict):
            recs_c = so.get("recommended_commands") or []
            cmd_ok = False
            if len(recs_c) >= 2:
                t0, t1 = shlex.split(recs_c[0]), shlex.split(recs_c[1])
                cmd_ok = (t0[2] == str(sd) and t1[2] == str(sd) and t1[t1.index("--output") + 1] == "suspect_trace.json")
            summ_out = {"rc": rc_s, "seg_info": so.get("segment"), "link_domains": len(((so.get("link_check") or {}).get("domains") or [])), "link_healthy": (so.get("link_check") or {}).get("healthy"), "elapsed_ms": round((so.get("elapsed_ns") or 0) / 1e6, 2), "rec_cmds_ok": cmd_ok}
        else:
            summ_out = {"rc": rc_s, "err": se or es_s[-120:]}
        rc_t, ot, et = _run_cli(py_bin, ["analyze-hccl", str(sd), "--ranks", "0", "1", "2", "3", "4", "5", "6", "7", "--minimum-ns", "1000000", "--marker-noise-ns", "10000"], 120)
        tj, te = _safe_json(ot)
        tgt_out = {"rc": rc_t, "status": tj.get("status") if isinstance(tj, dict) else None, "selected": tj.get("selected_ranks") if isinstance(tj, dict) else None, "missing_clk": tj.get("missing_clock_ranks") if isinstance(tj, dict) else None, "err": (None if isinstance(tj, dict) else (te or et[-120:]))}
    rc_an, oan, ean = _run_cli(py_bin, ["analyze-hccl", "--minimum-ns", "1000000", "--marker-noise-ns", "10000", str(sd)], 240)
    m = re.search(r'"status"\s*:\s*"([^"]+)"', oan)
    if i == 0:
        pf_p = sd.parent / f"{sd.name}.perfetto.json"
        rc_pf, _, _ = _run_cli(py_bin, ["export-perfetto", str(sd), "--output", str(pf_p)], 240)
        valid = False; sz = ev = 0
        if rc_pf == 0 and pf_p.is_file():
            sz = pf_p.stat().st_size
            pj, _ = _safe_json(pf_p.read_text(encoding="utf-8"))
            valid = isinstance(pj, dict) and "traceEvents" in pj
            ev = len(pj.get("traceEvents", [])) if valid else 0
        pf = {"rc": rc_pf, "valid": valid, "size": sz, "events": ev}
    segs.append({
        "seg": sd.name, "steps": sj.get("steps"), "bucket_count": sj.get("bucket_count"), "tar_pat_ok": tar_pat_ok,
        "flat_tars": len(flat_tars), "rank_dirs": len(rank_dirs), "n_tars": len(tars), "n_sums": len(sums), "n_lsums": len(lsums),
        "bundle_ok": bundle_ok, "ustar_bad": ustar_bad, "magics": sorted(magics), "shifts": sorted(shifts), "dropped": dropped, "cal_lens": sorted(cal_lens),
        "owd_total": owd_total, "owd_neg": owd_neg, "summarize": summ_out, "targeted_hccl": tgt_out,
        "analyze_link_raw": link_raw, "analyze_link_vs_base": link_base, "analyze_hccl_rc": rc_an, "analyze_hccl_status": m.group(1) if m else "", "perfetto": pf,
    })

vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
post = _probe_hosts(vc)
out = {
    "compat_replay_v0213": compat,
    "env_check_ok": all(len(e) == 1 and e[0].startswith("LD_PRELOAD=") for e in envs),
    "loss_node": loss_node, "loss_count": len(losses), "lr_count": len(lrs), "loss_first": losses.get(1), "loss_last": losses.get(max(losses)) if losses else None,
    "times_all": _stats([ms for _, ms in times], 3), "times_steady_gt5": _stats([ms for it, ms in times if it > 5], 3),
    "slow_its_ge600": [[it, round(ms, 1)] for it, ms in times if ms >= 600.0],
    "cap_root_scatter": len(list(cap_dir.glob("rank*"))) + len(list(cap_dir.glob("batch0-rank*"))),
    "evicted_seg0": evicted_seg0, "kept_segs": [d.name for d in sdirs],
    "meta": meta_sum, "segs": segs,
    "post_ok_8": all(post[str(i)].get("ok") and post[str(i)].get("idle") == 8 and post[str(i)].get("left") == 0 and not post[str(i)].get("tmp") for i in range(8)),
    "post_map": {str(i): post[str(i)] for i in range(8)},
}
(base_dir / "case3a_summary.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
print("BC3A"); print(json.dumps(out)); print("EC3A")
'''


def _clean(t: object, lim: int = 240) -> str:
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
        "-o", "LogLevel=ERROR",
    ]
    py_bin = args["python_bin"]
    py_dir = str(Path(py_bin).parent).replace("\\", "/")
    r = subprocess.run(
        [ssh_bin, *opts, f"root@{args['entry_host']}", f"export PATH={py_dir}:$PATH; {py_bin} -B - {shlex.quote(json.dumps(args['remote_cfg']))}"],
        input=REMOTE_PY.encode("utf-8"), capture_output=True, timeout=360, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BC3A\n" in so and "\nEC3A" in so:
        sys.stdout.write(so.split("BC3A\n", 1)[1].split("\nEC3A", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 260)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
