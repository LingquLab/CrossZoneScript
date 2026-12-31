#!/usr/bin/env python3
"""v0.2.14 (e4f9c320) Step 2.3 (flat v0.2.13 compat replay) + Case 3A (8-node 64P single-SP PanGu, 64-bucket, TwoLevelControlPlane, 22it e1 seg=5 keep=4)."""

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

REMOTE_3A = r'''#!/usr/bin/env python3
import concurrent.futures
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import socket
import statistics
import struct
import subprocess
import sys
import tarfile
import threading
import time
from pathlib import Path

ITER_RE = re.compile(r"iteration\s+(\d+)\s*/\s*(\d+)")

OBSERVER_WRAPPER = r"""
import inspect as _txr_inspect, json as _txr_json, os as _txr_os, time as _txr_time
from pathlib import Path as _txr_Path
import torch.distributed as _txr_dist
import tilexr_straggler as _txr_pkg
import tilexr_straggler.training as _txr_tr
import tilexr_straggler.segments as _txr_sg
import tilexr_straggler.link_check as _txr_lc

_TXR_META_DIR = _txr_Path(_txr_os.environ["TXR_3A_META_DIR"])
_TXR_MIB = float(1024 * 1024)
_TXR_SEG_STEPS = int(_txr_os.environ["TXR_3A_SEG_STEPS"])
_TXR_SEG_KEEP = int(_txr_os.environ["TXR_3A_SEG_KEEP"])
_TXR_REC = {
    "rank": None, "domain_rank": None, "domain_id": None,
    "ts_default_profile": _txr_inspect.signature(_txr_tr.training_session).parameters["link_check_profile"].default,
    "is_two_level": None, "is_host_leader": None, "leader_group_size": None,
    "leader_rounds_deltas": [], "leader_rounds_total": None,
    "link_instantiated": False, "init_flags_seen": None, "listen_fd_seen": None,
    "init_prime_count": 0, "init_prime_ms": None, "prime_handle_nonzero": None,
    "prime_mem_delta_mib": None, "destroy_count": 0, "destroy_ok": None, "destroy_ms": None,
    "destroy_mem_freed_mib": None, "entry_mem_used_mib": None,
    "plan_layers": None, "batch_calls": [], "seg_calls": [], "seg_timings": [], "dyn_events": [],
}

def _txr_mem():
    try:
        import torch
        free_b, total_b = torch.npu.mem_get_info()
        return (total_b - free_b) / _TXR_MIB
    except Exception:
        return None

def _txr_save():
    try:
        rk = _TXR_REC["rank"]
        if rk is None:
            return
        _TXR_META_DIR.mkdir(parents=True, exist_ok=True)
        p = _TXR_META_DIR / f"rank{int(rk):05d}.json"
        tmp = _TXR_META_DIR / f"rank{int(rk):05d}.json.tmp"
        tmp.write_text(_txr_json.dumps(_TXR_REC), encoding="utf-8")
        _txr_os.replace(str(tmp), str(p))
    except Exception:
        pass

_orig_ts = _txr_tr.training_session
def _wrap_ts(*args, **kwargs):
    kwargs["segment_steps"] = _TXR_SEG_STEPS
    kwargs["segment_keep"] = _TXR_SEG_KEEP
    kwargs.pop("link_check_profile", None)
    return _orig_ts(*args, **kwargs)
_txr_tr.training_session = _wrap_ts
_txr_pkg.training_session = _wrap_ts

_orig_sg_init = _txr_sg.Segments.__init__
def _wrap_sg_init(self, *args, **kwargs):
    _orig_sg_init(self, *args, **kwargs)
    _TXR_REC["rank"] = int(self.window.rank)
    _TXR_REC["entry_mem_used_mib"] = _txr_mem()
    ctl = getattr(self, "_control", None)
    if ctl is not None:
        _TXR_REC["is_two_level"] = bool(getattr(ctl, "is_two_level", False))
        _TXR_REC["is_host_leader"] = bool(getattr(ctl, "is_host_leader", False))
        lg = getattr(ctl, "_leader_group", None)
        if lg is not None:
            try:
                _TXR_REC["leader_group_size"] = int(_txr_dist.get_world_size(lg))
            except Exception:
                _TXR_REC["leader_group_size"] = -1
_txr_sg.Segments.__init__ = _wrap_sg_init

_orig_sg_close = _txr_sg.Segments.close
def _wrap_sg_close(self, *args, **kwargs):
    seg_no = self.number
    steps_snap = list(self.steps)
    allow_ctrl = kwargs.get("allow_control", True)
    ctl = getattr(self, "_control", None)
    lr0 = getattr(ctl, "leader_rounds", None)
    rv = _orig_sg_close(self, *args, **kwargs)
    lr1 = getattr(ctl, "leader_rounds", None)
    dlr = (int(lr1) - int(lr0)) if (lr0 is not None and lr1 is not None) else None
    _TXR_REC["seg_calls"].append({"seg": seg_no, "steps": steps_snap, "allow_control": allow_ctrl, "leader_rounds_delta": dlr})
    if dlr is not None:
        _TXR_REC["leader_rounds_deltas"].append({"seg": seg_no, "delta": dlr})
    ls = self.window._clock_info.get("last_segment")
    if isinstance(ls, dict) and ls.get("number") == seg_no:
        _TXR_REC["seg_timings"].append(dict(ls))
    return rv
_txr_sg.Segments.close = _wrap_sg_close

_orig_sg_shutdown = _txr_sg.Segments.shutdown
def _wrap_sg_shutdown(self, *args, **kwargs):
    ctl = getattr(self, "_control", None)
    rv = _orig_sg_shutdown(self, *args, **kwargs)
    if ctl is not None and getattr(ctl, "leader_rounds", None) is not None:
        _TXR_REC["leader_rounds_total"] = int(ctl.leader_rounds)
    _TXR_REC["dyn_events"] = list(self.window._clock_info.get("dynamic_events") or [])
    _txr_save()
    return rv
_txr_sg.Segments.shutdown = _wrap_sg_shutdown

_orig_bk_prime = _txr_lc.CtypesLinkBackend.init_and_prime
def _wrap_bk_prime(self, domain_plan, prime_layers, *args, **kwargs):
    sig = _txr_inspect.signature(_orig_bk_prime)
    _TXR_REC["init_flags_seen"] = kwargs.get("init_flags", sig.parameters["init_flags"].default)
    _TXR_REC["listen_fd_seen"] = int(kwargs.get("listen_fd", sig.parameters["listen_fd"].default))
    return _orig_bk_prime(self, domain_plan, prime_layers, *args, **kwargs)
_txr_lc.CtypesLinkBackend.init_and_prime = _wrap_bk_prime

_orig_lc_init = _txr_lc.LinkCheckSession.__init__
def _wrap_lc_init(self, domain_plan, *args, **kwargs):
    _orig_lc_init(self, domain_plan, *args, **kwargs)
    _TXR_REC["link_instantiated"] = True
    _TXR_REC["domain_rank"] = int(domain_plan.domain_rank)
    _TXR_REC["domain_id"] = int(domain_plan.domain_id)
    _TXR_REC["rank"] = int(domain_plan.domain_global_ranks[domain_plan.domain_rank])
    if domain_plan.domain_rank == 0:
        _TXR_REC["plan_layers"] = [s.name for s in domain_plan.layers]
_txr_lc.LinkCheckSession.__init__ = _wrap_lc_init

_orig_lc_prime = _txr_lc.LinkCheckSession.init_and_prime
def _wrap_lc_prime(self, *args, **kwargs):
    _TXR_REC["init_prime_count"] += 1
    u0 = _txr_mem()
    t0 = _txr_time.perf_counter_ns()
    rv = _orig_lc_prime(self, *args, **kwargs)
    dt_ms = (_txr_time.perf_counter_ns() - t0) / 1e6
    u1 = _txr_mem()
    _TXR_REC["init_prime_ms"] = round(dt_ms, 3)
    _TXR_REC["prime_mem_delta_mib"] = round(u1 - u0, 3) if (u0 is not None and u1 is not None) else None
    hv = getattr(getattr(self._backend, "_handle", None), "value", None)
    _TXR_REC["prime_handle_nonzero"] = bool(hv)
    return rv
_txr_lc.LinkCheckSession.init_and_prime = _wrap_lc_prime

_orig_lc_run = _txr_lc.LinkCheckSession._run
def _wrap_lc_run(self, window, step, layers, *args, **kwargs):
    rv = _orig_lc_run(self, window, step, layers, *args, **kwargs)
    _TXR_REC["batch_calls"].append({
        "step": step, "tier": kwargs.get("tier"),
        "seg": _txr_Path(kwargs["segment_dir"]).name if kwargs.get("segment_dir") is not None else None,
        "res": dict(rv) if isinstance(rv, dict) else rv,
    })
    return rv
_txr_lc.LinkCheckSession._run = _wrap_lc_run

_orig_lc_close = _txr_lc.LinkCheckSession.close
def _wrap_lc_close(self, *args, **kwargs):
    _TXR_REC["destroy_count"] += 1
    u0 = _txr_mem()
    t0 = _txr_time.perf_counter_ns()
    try:
        rv = _orig_lc_close(self, *args, **kwargs)
        _TXR_REC["destroy_ok"] = True
        return rv
    except Exception:
        _TXR_REC["destroy_ok"] = False
        raise
    finally:
        _TXR_REC["destroy_ms"] = round((_txr_time.perf_counter_ns() - t0) / 1e6, 3)
        u1 = _txr_mem()
        _TXR_REC["destroy_mem_freed_mib"] = round(u0 - u1, 3) if (u0 is not None and u1 is not None) else None
        _txr_save()
_txr_lc.LinkCheckSession.close = _wrap_lc_close
"""


def _run(argv, timeout=180):
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or ""), (p.stderr or "")
    except Exception as exc:
        return -1, "", str(exc)


def _ssh_argv(ip, cmd):
    return [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR",
        f"root@{ip}", cmd,
    ]


def _local_eth0_ip():
    return subprocess.run(["ip", "-4", "-o", "addr", "show", "eth0"], capture_output=True, text=True).stdout.split()[3].split("/")[0]


def _probe_hosts(vc_hosts):
    rt = json.loads(Path("/user/config/jobstart_hccl.json").read_bytes())
    by_rank = {int(str(d["rank_id"])): d for d in rt.get("rank_list", [])}
    node_l1 = {}
    for ni in range(len(vc_hosts)):
        d0 = by_rank.get(ni * 8)
        if d0:
            node_l1[ni] = next((str(lv.get("net_instance_id", "")) for lv in (d0.get("level_list") or []) if int(lv.get("net_layer", -1)) == 1), "")[:8]
    my_host = os.uname().nodename.split(".")[0]
    code = (
        "import json, os, subprocess\n"
        "from pathlib import Path\n"
        "smi=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10).stdout\n"
        "idle=sum(1 for l in smi.splitlines() if 'No running processes found in NPU' in l)\n"
        "e4=subprocess.run(['ip','-4','-o','addr','show','eth0'],capture_output=True,text=True,timeout=5).stdout.split()\n"
        "ip=e4[3].split('/')[0] if len(e4)>=4 else ''\n"
        "me=os.getpid(); left=[]\n"
        "for pid in os.listdir('/proc'):\n"
        "  if not pid.isdigit() or int(pid)==me: continue\n"
        "  try: c=open(f'/proc/{pid}/cmdline','rb').read().replace(b'\\x00',b' ').decode('utf-8','replace')\n"
        "  except OSError: continue\n"
        "  if any(k in c for k in ('pretrain_omni','torchrun','launch_omni_','txr_24p','txr_2pod')): left.append(int(pid))\n"
        "tmp_res={}\n"
        "for pfx in ('tilexr-probe','tilexr-ctl','tilexr-topo','tilexr-link'):\n"
        "  hits=[p.name for p in Path('/tmp').glob(pfx+'*')]\n"
        "  if hits: tmp_res[pfx]=hits[:6]\n"
        "print('BP'); print(json.dumps({'host':os.uname().nodename.split('.')[0],'ip':ip,'idle':idle,'leftover':left,'tmp_residue':tmp_res})); print('EP')\n"
    )
    def one(it):
        idx, h = it
        av = ["python3", "-B", "-"] if (idx == 0 or h.split(".")[0] == my_host) else _ssh_argv(h, "python3 -B -")
        try:
            r = subprocess.run(av, input=code, capture_output=True, text=True, timeout=25)
            so = (r.stdout or "").replace("\r", "")
            if "BP\n" in so and "EP" in so:
                return idx, {"ok": True, "l1": node_l1.get(idx, ""), **json.loads(so.split("BP\n", 1)[1].split("EP", 1)[0].strip())}
        except Exception as exc:
            return idx, {"ok": False, "l1": node_l1.get(idx, ""), "err": str(exc)[:80]}
        return idx, {"ok": False, "l1": node_l1.get(idx, ""), "rc": r.returncode}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(vc_hosts)) as ex:
        return dict(ex.map(one, enumerate(vc_hosts)))


def _install_verify(worker_ips, py_bin, whl_path: str):
    my_ip = _local_eth0_ip()
    code = (
        "import hashlib, json, subprocess, sys\n"
        f"r=subprocess.run([{py_bin!r},'-m','pip','install','--no-deps','--force-reinstall',{whl_path!r}],capture_output=True,text=True,timeout=120)\n"
        "if r.returncode!=0: print('BI'); print(json.dumps({'ok':False,'err':(r.stderr or '')[-180:]})); print('EI'); sys.exit(0)\n"
        f"c=subprocess.run([{py_bin!r},'-B','-c','import hashlib,json,importlib.metadata as md,tilexr_straggler,tilexr_straggler.control_plane as cp; from tilexr_straggler._libs import probe_lib_path; from pathlib import Path; ld=Path(tilexr_straggler.__file__).parent/\"lib\"; lc=ld/\"libtile-comm.so\"; ll=ld/\"libtilexr-link.so\"; po=ld/\"tilexr/kernels/tilexr_alltoall_a5_probe_kernel.o\"; print(json.dumps({{\"ver\":md.version(\"tilexr-straggler\"),\"has_2lvl\":hasattr(cp,\"TwoLevelControlPlane\"),\"lc_sha12\":hashlib.sha256(lc.read_bytes()).hexdigest()[:12],\"ll_size\":ll.stat().st_size,\"ll_sha12\":hashlib.sha256(ll.read_bytes()).hexdigest()[:12],\"po_sha12\":hashlib.sha256(po.read_bytes()).hexdigest()[:12],\"plib\":str(probe_lib_path())}}))'],capture_output=True,text=True,timeout=20)\n"
        "d=json.loads(c.stdout.strip().splitlines()[-1]) if c.returncode==0 else {'err':c.stderr[-140:]}\n"
        "print('BI'); print(json.dumps({'ok':(c.returncode==0),'host':__import__('os').uname().nodename.split('.')[0],**d})); print('EI')\n"
    )
    def one(it):
        idx, ip = it
        av = [py_bin, "-B", "-"] if ip == my_ip else _ssh_argv(ip, f"{py_bin} -B -")
        r = subprocess.run(av, input=code, capture_output=True, text=True, timeout=150)
        so = (r.stdout or "").replace("\r", "")
        if "BI\n" in so and "EI" in so:
            return str(idx), json.loads(so.split("BI\n", 1)[1].split("EI", 1)[0].strip())
        return str(idx), {"ok": False, "rc": r.returncode}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(worker_ips)) as ex:
        return dict(ex.map(one, list(enumerate(worker_ips))))


def _run_cli(host_ip, py_bin, cli_args, timeout=240):
    py_dir = str(Path(py_bin).parent)
    cmd = f"export PATH={shlex.quote(py_dir)}:$PATH ASCEND_VISIBLE_DEVICES='' CUDA_VISIBLE_DEVICES=''; tilexr-straggler " + " ".join(shlex.quote(str(a)) for a in cli_args)
    if host_ip == _local_eth0_ip():
        return _run(["bash", "-c", cmd], timeout=timeout)
    return _run(_ssh_argv(host_ip, cmd), timeout=timeout)


def _pick_free_port(start_port):
    for p in range(start_port, start_port + 80):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("", p))
                return p
            except OSError:
                continue
    raise RuntimeError("no free port")


def _mm(vals, nd=3):
    if not vals:
        return None
    return {"n": len(vals), "min": round(min(vals), nd), "med": round(statistics.median(vals), nd), "max": round(max(vals), nd)}


def _stats(vals, nd=3):
    if not vals:
        return None
    return {
        "n": len(vals), "mean": round(statistics.mean(vals), nd),
        "median": round(statistics.median(vals), nd),
        "min": round(min(vals), nd), "max": round(max(vals), nd),
        "stdev": round(statistics.stdev(vals), nd) if len(vals) > 1 else 0.0,
    }


def _summarize_phase_dicts(dicts):
    if not dicts:
        return None
    out = {"n": len(dicts)}
    for k in ("prepare_ms", "write_ms", "bundle_ms", "publish_ms", "pause_ms"):
        vs = [float(d[k]) for d in dicts if isinstance(d.get(k), (int, float))]
        if vs:
            out[k] = _mm(vs, 3)
    out["skipped_true"] = sum(1 for d in dicts if d.get("skipped") is True)
    out["numbers"] = sorted({d.get("number") for d in dicts if d.get("number") is not None})
    out["effective_lengths"] = sorted({d.get("effective_length") for d in dicts if d.get("effective_length") is not None})
    return out


def _trim_link_out(parsed):
    d0 = parsed["domains"][0] if parsed.get("domains") else {}
    an = dict(d0.get("analysis") or {})
    if isinstance(an.get("suspects"), list):
        an["suspects"] = [str(s)[:8] for s in an["suspects"]]
    return {
        "status": parsed.get("status"), "healthy": parsed.get("healthy"),
        "n_domains": len(parsed.get("domains") or []),
        "complete": d0.get("complete"), "n_present": len(d0.get("present_ranks") or []),
        "fault_class": an.get("fault_class"),
        "baseline_mode": an.get("evidence", {}).get("baseline_mode") if isinstance(an.get("evidence"), dict) else None,
        "slow_pairs": an.get("evidence", {}).get("slow_pairs") if isinstance(an.get("evidence"), dict) else None,
        "suspects": an.get("suspects"),
    }


def _parse_losses_lr(log_dir: Path, n_nodes: int):
    for nr in range(n_nodes - 1, -1, -1):
        lp = log_dir / f"node{nr}.log"
        if not lp.is_file():
            continue
        losses, lrs, times = {}, {}, []
        for ln in lp.read_text(encoding="utf-8", errors="replace").splitlines():
            mi = ITER_RE.search(ln)
            if not mi:
                continue
            it = int(mi.group(1))
            ml = re.search(r"lm loss\s*:\s*([0-9.eE+-]+)", ln) or re.search(r"\bloss\s*:\s*([0-9.eE+-]+)", ln)
            if ml:
                losses[it] = ml.group(1)
            mr = re.search(r"learning rate\s*:\s*([0-9.eE+-]+)", ln)
            if mr:
                lrs[it] = mr.group(1)
            mt = re.search(r"elapsed time per iteration \(ms\)\s*:\s*([0-9.eE+-]+)", ln)
            if mt:
                times.append((it, float(mt.group(1))))
        if losses:
            return f"node{nr}.log", losses, lrs, times
    return "", {}, {}, []


def _analyze_bucketed_seg(seg_dir: Path, cli_ip: str, py_bin: str, world_size: int, *, run_summ: bool, run_pf: bool, run_targeted: bool, base_seg: Path | None):
    sj = json.loads((seg_dir / "segment.json").read_text(encoding="utf-8"))
    flat_tars = sorted(p.name for p in seg_dir.glob("host_*.tar"))
    rank_dirs = sorted(p.name for p in seg_dir.iterdir() if p.name.startswith("rank"))
    tars = sorted(seg_dir.glob("b*/host_*.tar"))
    sums = sorted(seg_dir.glob("b*/host_*.node_summary.json"))
    for _ in range(40):
        if len(sums) >= len(tars) and len(tars) > 0:
            break
        time.sleep(0.5)
        sums = sorted(seg_dir.glob("b*/host_*.node_summary.json"))
    lsums = sorted(seg_dir.glob("b*/host_*.link_summary.json"))
    bundles = sj.get("bundles") or []
    tar_pat_ok = bool(bundles) and all(bool(re.fullmatch(r"b\d{2}/host_\d{5}\.tar", str(b.get("tar", "")))) for b in bundles)

    dropped = sampled_out = ustar_bad = owd_total = owd_neg = 0
    magics, shifts, cal_lens = set(), set(), set()
    for tp in tars:
        with tarfile.open(tp, "r:") as tf:
            for m in tf.getmembers():
                if not m.isfile():
                    continue
                if (m.uid, m.gid, m.uname, m.gname) != (0, 0, "", ""):
                    ustar_bad += 1
                raw = tf.extractfile(m).read()
                if m.name.endswith(".bin") and len(raw) >= 64:
                    magics.add(raw[:7].decode("ascii", "replace"))
                    shifts.add(int(struct.unpack_from("<Q", raw, 56)[0]))
                    if raw[-17] == 0x84:
                        dr, so = struct.unpack_from("<QQ", raw, len(raw) - 16)
                        dropped += dr
                        sampled_out += so
                elif m.name.endswith("clock.json"):
                    cj = json.loads(raw.decode("utf-8"))
                    cal_lens.add(len(cj.get("calibrations") or []))

    bundle_ok = None
    link_raw = link_base = None
    if lsums:
        bchecks = []
        for lp in lsums:
            lo = json.loads(lp.read_text(encoding="utf-8"))
            ranks = lo.get("ranks") or []
            bchecks.append(lo.get("schema") == "tilexr_link_summary.v1" and lo.get("format") == "host_bundle" and lo.get("complete") is True and len(ranks) == 8)
            for rep in ranks:
                for _, ld in (rep.get("layers") or {}).items():
                    for _, ov in (ld.get("peer_owd_ns") or {}).items():
                        owd_total += 1
                        if float(ov) < 0:
                            owd_neg += 1
        bundle_ok = (len(bchecks) == world_size // 8 and all(bchecks))
        rc_l, out_l, err_l = _run_cli(cli_ip, py_bin, ["analyze-link", str(seg_dir)], timeout=90)
        link_raw = {"rc": 0, **_trim_link_out(json.loads(out_l.strip()))} if rc_l == 0 else {"rc": rc_l, "err": err_l[-140:]}
        if base_seg is not None:
            rc_lb, out_lb, err_lb = _run_cli(cli_ip, py_bin, ["analyze-link", str(seg_dir), "--baseline-segment", str(base_seg)], timeout=90)
            link_base = {"rc": 0, **_trim_link_out(json.loads(out_lb.strip()))} if rc_lb == 0 else {"rc": rc_lb, "err": err_lb[-140:]}

    summ_out = None
    if run_summ:
        rc_s, out_s, err_s = _run_cli(cli_ip, py_bin, ["summarize-segment", str(seg_dir)], timeout=90)
        if rc_s == 0:
            so = json.loads(out_s)
            recs = so.get("recommended_commands") or []
            cmd_ok = False
            if len(recs) >= 2:
                t0, t1 = shlex.split(recs[0]), shlex.split(recs[1])
                cmd_ok = (t0[2] == str(seg_dir) and t1[2] == str(seg_dir) and t1[t1.index("--output") + 1] == "suspect_trace.json")
            summ_out = {
                "rc": 0,
                "n_node_summaries": (so.get("segment") or {}).get("n_node_summaries"),
                "bucket_count": (so.get("segment") or {}).get("bucket_count"),
                "link_domains": len(((so.get("link_check") or {}).get("domains") or [])),
                "link_healthy": (so.get("link_check") or {}).get("healthy"),
                "elapsed_ms": round((so.get("elapsed_ns") or 0) / 1e6, 2),
                "n_rec_cmds": len(recs), "rec_cmds_ok": cmd_ok,
            }
        else:
            summ_out = {"rc": rc_s, "err": err_s[-160:]}

    tgt_out = None
    if run_targeted:
        rc_t, out_t, err_t = _run_cli(cli_ip, py_bin, ["analyze-hccl", str(seg_dir), "--ranks", "0", "1", "2", "3", "4", "5", "6", "7", "--minimum-ns", "1000000", "--marker-noise-ns", "10000"], timeout=120)
        try:
            to = json.loads(out_t)
            tgt_out = {"rc": rc_t, "status": to.get("status"), "selected_ranks": to.get("selected_ranks"), "missing_clock_ranks": to.get("missing_clock_ranks"), "reason": to.get("reason")}
        except Exception as exc:
            tgt_out = {"rc": rc_t, "parse_err": repr(exc)[:100], "out_head": out_t[:180], "err": err_t[-160:]}

    rc_an, out_an, _ = _run_cli(cli_ip, py_bin, ["analyze-hccl", "--minimum-ns", "1000000", "--marker-noise-ns", "10000", str(seg_dir)], timeout=240)
    m = re.search(r'"status"\s*:\s*"([^"]+)"', out_an)
    pf = None
    if run_pf:
        pf_p = seg_dir.parent / f"{seg_dir.name}.perfetto.json"
        rc_pf, _, _ = _run_cli(cli_ip, py_bin, ["export-perfetto", str(seg_dir), "--output", str(pf_p)], timeout=240)
        valid, sz, ev = False, 0, 0
        if rc_pf == 0 and pf_p.is_file():
            sz = pf_p.stat().st_size
            obj = json.loads(pf_p.read_text(encoding="utf-8"))
            valid = isinstance(obj, dict) and "traceEvents" in obj
            ev = len(obj.get("traceEvents", [])) if valid else 0
        pf = {"rc": rc_pf, "valid": valid, "size": sz, "events": ev}

    return {
        "seg": seg_dir.name, "steps": sj.get("steps"),
        "bucket_count": sj.get("bucket_count"), "tar_pat_ok": tar_pat_ok,
        "flat_tars_in_root": len(flat_tars), "rank_dirs_in_root": len(rank_dirs),
        "n_tars": len(tars), "n_sums": len(sums), "n_lsums": len(lsums), "bundle_ok": bundle_ok,
        "ustar_bad": ustar_bad, "magics": sorted(magics), "shifts": sorted(shifts),
        "dropped": dropped, "cal_lens": sorted(cal_lens),
        "owd_total": owd_total, "owd_neg": owd_neg,
        "summarize": summ_out, "targeted_hccl": tgt_out,
        "analyze_link_raw": link_raw, "analyze_link_vs_base": link_base,
        "analyze_hccl_rc": rc_an, "analyze_hccl_status": m.group(1) if m else "",
        "perfetto": pf,
    }


def _summarize_meta(meta_dir: Path, world_size: int):
    rfiles = sorted(meta_dir.glob("rank*.json"))
    if not rfiles:
        return {"n_ranks": 0}
    recs = [json.loads(p.read_text(encoding="utf-8")) for p in rfiles]
    r0 = next((r for r in recs if r.get("domain_rank") == 0), recs[0])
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
    return {
        "n_ranks": len(recs), "expected": world_size,
        "ts_default_profiles": sorted({str(r.get("ts_default_profile")) for r in recs}),
        "is_two_level_all": all(r.get("is_two_level") is True for r in recs),
        "leader_count": len(leaders),
        "leader_group_sizes": sorted({r.get("leader_group_size") for r in leaders}),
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
        "plan_layers": r0.get("plan_layers"),
        "calls": calls,
        "observer_seg_phases": {str(k): _summarize_phase_dicts(v) for k, v in sorted(by_seg.items())},
        "dyn_events_r0": r0.get("dyn_events"),
    }


def _run_compat_replay(my_ip, py_bin, compat_root: str):
    sr = Path(compat_root)
    if not sr.is_dir():
        return {"skipped": "missing_dir"}
    segs = sorted(sd for ident in sr.iterdir() if ident.is_dir() for sd in ident.iterdir() if sd.is_dir() and (sd / "segment.json").is_file())
    if len(segs) < 2:
        return {"skipped": f"found_{len(segs)}_segs"}
    sd0, sd1 = segs[0], segs[1]
    rc_s, out_s, err_s = _run_cli(my_ip, py_bin, ["summarize-segment", str(sd1)], timeout=60)
    rc_l, out_l, err_l = _run_cli(my_ip, py_bin, ["analyze-link", str(sd1), "--baseline-segment", str(sd0)], timeout=90)
    rc_h, out_h, err_h = _run_cli(my_ip, py_bin, ["analyze-hccl", str(sd1), "--ranks", "0", "1", "2", "3", "4", "5", "6", "7", "--minimum-ns", "1000000", "--marker-noise-ns", "10000"], timeout=120)
    res = {"ok": (rc_s == 0 and rc_l == 0 and rc_h == 0), "summ_rc": rc_s, "link_rc": rc_l, "hccl_rc": rc_h}
    if rc_s == 0:
        try:
            sj = json.loads(out_s)
            res["summ_n_node_summaries"] = (sj.get("segment") or {}).get("n_node_summaries")
            res["summ_layout"] = (sj.get("segment") or {}).get("layout")
            res["summ_link_healthy"] = (sj.get("link_check") or {}).get("healthy")
            res["summ_link_domains"] = len(((sj.get("link_check") or {}).get("domains") or []))
            res["summ_elapsed_ms"] = round((sj.get("elapsed_ns") or 0) / 1e6, 2)
        except Exception as exc:
            res["summ_parse_err"] = repr(exc)[:100]
    else:
        res["summ_err"] = err_s[-120:]
    if rc_l == 0:
        try:
            lj = json.loads(out_l)
            res["link_healthy"] = lj.get("healthy")
        except Exception as exc:
            res["link_parse_err"] = repr(exc)[:100]
    try:
        hj = json.loads(out_h)
        res["hccl_status"] = hj.get("status")
        res["hccl_selected_ranks"] = hj.get("selected_ranks")
        res["hccl_missing_clock_ranks"] = hj.get("missing_clock_ranks")
        res["hccl_reason"] = hj.get("reason")
        res["hccl_keys"] = sorted(hj.keys())[:12]
    except Exception as exc:
        res["hccl_parse_err"] = repr(exc)[:100]
        res["hccl_out_head"] = out_h[:200]
        res["hccl_err"] = err_h[-160:]
    return res


def main():
    rcfg = json.loads(sys.argv[1])
    whl_path = rcfg["whl_path"]
    assert hashlib.sha256(Path(whl_path).read_bytes()).hexdigest() == rcfg["expected_sha"]

    vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
    pre = _probe_hosts(vc)
    if len(vc) < 8 or not all(pre[i].get("ok") and pre[i].get("idle") == 8 and not pre[i].get("leftover") for i in range(8)):
        print("B3A"); print(json.dumps({"aborted": "not_all_8_idle", "pre": {str(k): {"idle": v.get("idle"), "l1": v.get("l1"), "left": len(v.get("leftover") or [])} for k, v in sorted(pre.items())}})); print("E3A"); return

    l1_set = sorted({pre[i]["l1"] for i in range(8)})
    my_ip = _local_eth0_ip()
    worker_ips = [pre[i]["ip"] for i in range(8)]
    py_bin = rcfg["python_bin"]

    w_inst = _install_verify(worker_ips, py_bin, whl_path)
    if not all(v.get("ok") and v.get("ver") == "0.2.14" and v.get("has_2lvl") and v.get("ll_size") == 67816 and v.get("lc_sha12") == rcfg["expected_lc_sha12"] and v.get("ll_sha12") == rcfg["expected_ll_sha12"] and v.get("po_sha12") == rcfg["expected_po_sha12"] for v in w_inst.values()):
        print("B3A"); print(json.dumps({"aborted": "install_verify_fail", "w_inst": w_inst})); print("E3A"); return
    plib = str(w_inst["0"]["plib"])

    # Step 2.3 backward compat replay on flat v0.2.13 Run A (pure CPU, read-only)
    compat = _run_compat_replay(my_ip, py_bin, rcfg["compat_segments_root"])

    # Case 3A: 64P PanGu default zero-arg core3 (22 iters, e1, seg=5, keep=4)
    ws = Path(rcfg["ws_root"])
    cfg = json.loads((ws / "runs/pangu32p-big24l-r2/cfg.json").read_text(encoding="utf-8"))
    cfg["local_tmp_root"] = rcfg["local_tmp_root"]
    base_dir = Path(rcfg["run_root"])
    if base_dir.exists():
        shutil.rmtree(base_dir)
    log_dir = base_dir / "logs"
    cap_dir = base_dir / "capture"
    meta_dir = base_dir / "meta"
    log_dir.mkdir(parents=True, exist_ok=True)
    meta_dir.mkdir(parents=True, exist_ok=True)
    rt_path = Path("/user/config/jobstart_hccl.json")

    iters, step_every, seg_steps, seg_keep = 22, 1, 5, 4
    port = _pick_free_port(31910)
    extra_args = list(cfg["pangu_args"]) + [
        "--train-iters", str(iters), "--seed", "42", "--log-interval", "1",
        "--enable-tilexr", "--tilexr-capture-dir", str(cap_dir), "--tilexr-probe-step-every", str(step_every),
    ]
    psrc = cfg["pangu_source"]
    ascend_keys = ("LD_LIBRARY_PATH", "ASCEND_HOME_PATH", "ASCEND_TOOLKIT_HOME", "ASCEND_OPP_PATH", "ASCEND_CUSTOM_OPP_PATH", "ATB_HOME_PATH", "ASCEND_AICPU_PATH", "TOOLCHAIN_HOME", "PATH")
    ascend_exports = [f"export {k}={shlex.quote(os.environ[k])}" for k in ascend_keys if os.environ.get(k)]
    base_py = os.environ.get("PYTHONPATH", "")
    full_py = f"{psrc}:{base_py}" if base_py else psrc

    lpy_body = "\n".join([
        "import runpy, sys, cann_ops_nn, torch, torch_npu",
        "_og=torch.cuda.get_device_capability; torch.cuda.get_device_capability=lambda d=None:((0,0) if _og(d) is None else _og(d))",
        "if hasattr(torch,'npu') and hasattr(torch.npu,'get_device_capability'):",
        "    _ong=torch.npu.get_device_capability; torch.npu.get_device_capability=lambda d=None:((0,0) if _ong(d) is None else _ong(d))",
        "from PanGu.data_pipeline.tokenizer import tokenizer as _tk",
        "if hasattr(_tk,'_NullTokenizer'):",
        "    _N=_tk._NullTokenizer",
        "    if not hasattr(_N,'unique_identifiers'): _N.unique_identifiers=property(lambda s:{'class':'NullTokenizer','vocab_size':s.vocab_size})",
        "    if not hasattr(_N,'pad'): _N.pad=property(lambda s:s._eos_id)",
        "    if not hasattr(_N,'eos'): _N.eos=property(lambda s:s._eos_id)",
        "if hasattr(_tk,'TokenizerAdaptor'):",
        "    _A=_tk.TokenizerAdaptor",
        "    if not hasattr(_A,'pad'): _A.pad=property(lambda s:getattr(s.tokenizer,'pad',s.eod))",
        "    if not hasattr(_A,'eos'): _A.eos=property(lambda s:getattr(s.tokenizer,'eos',s.eod))",
        OBSERVER_WRAPPER,
        "sys.argv=['PanGu.entrypoints.pretrain_omni']+sys.argv[1:]",
        "runpy.run_module('PanGu.entrypoints.pretrain_omni',run_name='__main__')",
    ])

    abort_evt = threading.Event()
    t0 = time.monotonic()

    def launch(it):
        nr, ip = it
        lf = log_dir / f"node{nr}.log"
        lt = cfg["local_tmp_root"]
        plog = f"{lt}/plog/case3a/n{nr}"
        pyc = f"{lt}/pycache/case3a/n{nr}"
        lpy = f"{lt}/launch_omni_case3a_n{nr}.py"
        lines = [
            "set -uo pipefail",
            f"mkdir -p {plog!r} {pyc!r} {str(log_dir)!r} {str(meta_dir)!r}",
            "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || true",
            *ascend_exports,
            f"cd {psrc!r}",
            "for _v in $(env | awk -F= '/^(IBV_|RDMAV_|TILEXR_|PANGU_TILEXR_)/{print $1}'); do unset \"$_v\" || true; done",
            "unset LD_PRELOAD || true",
            f"export PYTHONPATH={full_py!r}:\"${{PYTHONPATH:-}}\"",
            f"export PYTHONPYCACHEPREFIX={pyc!r}",
            f"export ASCEND_PROCESS_LOG_PATH={plog!r}",
            f"export RANK_TABLE_FILE={str(rt_path)!r}",
            "export HCCL_DETERMINISTIC=true",
            "export TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1",
            "export HCCL_WHITELIST_DISABLE=1",
            "export GLOO_SOCKET_IFNAME=eth0",
            "export HCCL_SOCKET_IFNAME=eth0",
            "export CUDA_DEVICE_MAX_CONNECTIONS=1",
            "export PYTHONUNBUFFERED=1",
            f"cat <<'EOF_TXR_3A' > {lpy!r}",
            lpy_body,
            "EOF_TXR_3A",
            f"export LD_PRELOAD={plib!r}",
            f"export TXR_3A_META_DIR={shlex.quote(str(meta_dir))}",
            f"export TXR_3A_SEG_STEPS={seg_steps}",
            f"export TXR_3A_SEG_KEEP={seg_keep}",
            "env | grep -E '^(LD_PRELOAD|TILEXR_|IBV_|RDMAV_|PANGU_TILEXR_)' | sort > " + shlex.quote(str(log_dir / f"env{nr}.txt")) + " || true",
            f"{shlex.quote(str(Path(py_bin).parent / 'torchrun'))} --nnodes=8 --nproc_per_node=8 --node_rank={nr} --master_addr={worker_ips[0]} --master_port={port} {shlex.quote(lpy)} " + " ".join(shlex.quote(str(x)) for x in extra_args) + f" >{shlex.quote(str(lf))} 2>&1",
            "exit $?",
        ]
        av = ["bash", "-s"] if ip == my_ip else _ssh_argv(ip, "bash -s")
        p = subprocess.Popen(av, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        p.stdin.write("\n".join(lines) + "\n")
        p.stdin.close()
        deadline = time.monotonic() + 360
        rc = 0
        while p.poll() is None:
            if abort_evt.is_set() or time.monotonic() > deadline:
                rc = 124 if time.monotonic() > deadline else 125
                try: os.killpg(p.pid, signal.SIGTERM)
                except OSError: pass
                time.sleep(1.5)
                if p.poll() is None:
                    try: os.killpg(p.pid, signal.SIGKILL)
                    except OSError: pass
                pat = f"[l]aunch_omni_case3a_n{nr}"
                subprocess.run(["pkill", "-9", "-f", pat] if ip == my_ip else _ssh_argv(ip, f"pkill -9 -f {shlex.quote(pat)} || true"), capture_output=True, text=True, timeout=10)
                break
            time.sleep(0.5)
        if rc == 0:
            rc = p.returncode
        if rc != 0:
            abort_evt.set()
        return str(nr), rc

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        node_rcs = dict(ex.map(launch, list(enumerate(worker_ips))))
    wall_s = round(time.monotonic() - t0, 2)
    all_ok = all(v == 0 for v in node_rcs.values())

    envs = [(log_dir / f"env{nr}.txt").read_text(encoding="utf-8").splitlines() if (log_dir / f"env{nr}.txt").is_file() else [] for nr in range(8)]
    loss_node, losses, lrs, times = _parse_losses_lr(log_dir, 8)
    segs, meta_sum, cap_root_ranks, evicted_seg0 = [], None, 0, None
    if all_ok:
        time.sleep(2.5)
        cap_root_ranks = len(list(cap_dir.glob("rank*"))) + len(list(cap_dir.glob("batch0-rank*")))
        meta_sum = _summarize_meta(meta_dir, 64)
        sroot = cap_dir / "segments"
        if sroot.is_dir():
            sdirs = sorted(sd for ident in sroot.iterdir() if ident.is_dir() for sd in ident.iterdir() if sd.is_dir() and (sd / "segment.json").is_file())
            evicted_seg0 = ("00000000" not in [d.name for d in sdirs])
            base_seg = next((d for d in sdirs if d.name == "00000001"), sdirs[0] if sdirs else None)
            for i, sd in enumerate(sdirs):
                is_rt = sd.name in ("00000001", "00000002", "00000003")
                segs.append(_analyze_bucketed_seg(
                    sd, my_ip, py_bin, 64,
                    run_summ=(sd.name == "00000002"),
                    run_pf=(i == 0),
                    run_targeted=(sd.name == "00000002"),
                    base_seg=(base_seg if (base_seg is not None and sd != base_seg and is_rt) else None),
                ))

    err_tail = []
    if not all_ok:
        for nr in range(8):
            fp = log_dir / f"node{nr}.log"
            if not fp.is_file(): continue
            hits = [l.strip()[:160] for l in fp.read_text(encoding="utf-8", errors="replace").splitlines() if any(k in l for k in ("Traceback", "ValueError:", "RuntimeError:", "AssertionError:", "Error:"))][-3:]
            if hits: err_tail.append(f"[n{nr}] " + " | ".join(hits))

    post = _probe_hosts(vc)
    out = {
        "l1_set": l1_set, "w_inst_0": w_inst.get("0"), "compat_replay_v0213": compat,
        "all_ok": all_ok, "wall_s": wall_s, "node_rcs": node_rcs, "port": port,
        "env_check_ok": all(len(e) == 1 and e[0].startswith("LD_PRELOAD=") for e in envs),
        "loss_node": loss_node, "loss_count": len(losses), "lr_count": len(lrs),
        "loss_first": losses.get(1), "loss_last": losses.get(max(losses)) if losses else None,
        "times_all": _stats([ms for _, ms in times], 3),
        "times_steady_gt5": _stats([ms for it, ms in times if it > 5], 3),
        "slow_its_ge600": [[it, round(ms, 1)] for it, ms in times if ms >= 600.0],
        "cap_root_scatter": cap_root_ranks, "evicted_seg0": evicted_seg0,
        "meta": meta_sum, "segs": segs, "err_tail": err_tail,
        "post_ok_8": all(post[i].get("ok") and post[i].get("idle") == 8 and not post[i].get("leftover") and not post[i].get("tmp_residue") for i in range(8)),
        "post_map": {str(i): {"idle": post[i].get("idle"), "left": len(post[i].get("leftover") or []), "tmp": post[i].get("tmp_residue")} for i in range(8)},
        "run_root": str(base_dir),
    }
    (base_dir / "case3a_summary.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("B3A"); print(json.dumps(out)); print("E3A")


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
    r = subprocess.run(
        [ssh_bin, *opts, f"root@{args['entry_host']}", f"export PATH={py_dir}:$PATH; {py_bin} -B - {shlex.quote(json.dumps(args['remote_cfg']))}"],
        input=REMOTE_3A.encode("utf-8"), capture_output=True, timeout=780, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "B3A\n" in so and "\nE3A" in so:
        sys.stdout.write(so.split("B3A\n", 1)[1].split("\nE3A", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
