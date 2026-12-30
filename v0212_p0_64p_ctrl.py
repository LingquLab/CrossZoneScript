#!/usr/bin/env python3
"""P0: 64P single-SP PanGu v0.2.12 (fd348e0a) default core3 vs no-whl symmetric control (A1 -> C -> A2).

- Dynamically picks 8 idle nodes from target L1 superpod (prefers preferred_indices [2..9]).
- Zero preemption, zero manual low-level env, zero LD_PRELOAD on A1/A2.
- Collects symmetric overhead, 60/60 loss & LR parity, init/destroy/VRAM, core3 latency,
  56-pair inter-host OWD matrix quantiles, analyze-link/analyze-hccl/perfetto, and 16-node post idle map.
"""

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

REMOTE_P0 = r'''#!/usr/bin/env python3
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
import tilexr_straggler as _txr_pkg
import tilexr_straggler.training as _txr_tr
import tilexr_straggler.segments as _txr_sg
import tilexr_straggler.link_check as _txr_lc

_TXR_META_DIR = _txr_Path(_txr_os.environ["TXR_P0_META_DIR"])
_TXR_MIB = float(1024 * 1024)
_TXR_SEG_STEPS = int(_txr_os.environ["TXR_P0_SEG_STEPS"])
_TXR_SEG_KEEP = int(_txr_os.environ["TXR_P0_SEG_KEEP"])
_TXR_REC = {
    "rank": None, "domain_rank": None,
    "ts_default_profile": _txr_inspect.signature(_txr_tr.training_session).parameters["link_check_profile"].default,
    "link_instantiated": False, "link_so_loaded_at_entry": False,
    "entry_mem_used_mib": None, "entry_torch_alloc_mib": None,
    "init_flags_seen": None, "init_prime_count": 0, "init_prime_ms": None,
    "prime_handle_nonzero": None, "prime_mem_delta_mib": None, "prime_torch_delta_mib": None,
    "destroy_count": 0, "destroy_ok": None, "destroy_ms": None, "destroy_err": None, "destroy_mem_freed_mib": None,
    "plan": None, "batch_calls": [], "seg_calls": [], "dyn_events": [], "last_segment": None,
}

def _txr_mem():
    try:
        import torch
        free_b, total_b = torch.npu.mem_get_info()
        return (total_b - free_b) / _TXR_MIB, torch.npu.memory_allocated() / _TXR_MIB
    except Exception:
        return None, None

def _txr_has_link_so():
    try:
        return "libtilexr-link.so" in _txr_Path("/proc/self/maps").read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return False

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
    _TXR_REC["link_so_loaded_at_entry"] = _txr_has_link_so()
    u, a = _txr_mem()
    _TXR_REC["entry_mem_used_mib"] = u
    _TXR_REC["entry_torch_alloc_mib"] = a
_txr_sg.Segments.__init__ = _wrap_sg_init

_orig_sg_close = _txr_sg.Segments.close
def _wrap_sg_close(self, *args, **kwargs):
    seg_no = self.number
    steps_snap = list(self.steps)
    allow_ctrl = kwargs.get("allow_control", True)
    rv = _orig_sg_close(self, *args, **kwargs)
    _TXR_REC["seg_calls"].append({"seg": seg_no, "steps": steps_snap, "allow_control": allow_ctrl})
    return rv
_txr_sg.Segments.close = _wrap_sg_close

_orig_sg_shutdown = _txr_sg.Segments.shutdown
def _wrap_sg_shutdown(self, *args, **kwargs):
    rv = _orig_sg_shutdown(self, *args, **kwargs)
    _TXR_REC["dyn_events"] = list(self.window._clock_info.get("dynamic_events") or [])
    _TXR_REC["last_segment"] = self.window._clock_info.get("last_segment")
    _txr_save()
    return rv
_txr_sg.Segments.shutdown = _wrap_sg_shutdown

_orig_bk_prime = _txr_lc.CtypesLinkBackend.init_and_prime
def _wrap_bk_prime(self, domain_plan, prime_layers, *args, **kwargs):
    sig = _txr_inspect.signature(_orig_bk_prime)
    _TXR_REC["init_flags_seen"] = kwargs.get("init_flags", sig.parameters["init_flags"].default)
    return _orig_bk_prime(self, domain_plan, prime_layers, *args, **kwargs)
_txr_lc.CtypesLinkBackend.init_and_prime = _wrap_bk_prime

_orig_lc_init = _txr_lc.LinkCheckSession.__init__
def _wrap_lc_init(self, domain_plan, *args, **kwargs):
    _orig_lc_init(self, domain_plan, *args, **kwargs)
    _TXR_REC["link_instantiated"] = True
    _TXR_REC["domain_rank"] = int(domain_plan.domain_rank)
    _TXR_REC["rank"] = int(domain_plan.domain_global_ranks[domain_plan.domain_rank])
    if domain_plan.domain_rank == 0:
        _TXR_REC["plan"] = {
            "pod": domain_plan.pod, "domain_id": domain_plan.domain_id,
            "domain_size": domain_plan.domain_size,
            "layers": [{"id": s.layer_id, "kind": s.layer_kind, "name": s.name, "gs": s.group_size, "flags": s.flags} for s in domain_plan.layers],
            "all_prime_count": len(domain_plan.all_prime_layers),
        }
_txr_lc.LinkCheckSession.__init__ = _wrap_lc_init

_orig_lc_prime = _txr_lc.LinkCheckSession.init_and_prime
def _wrap_lc_prime(self, *args, **kwargs):
    _TXR_REC["init_prime_count"] += 1
    u0, a0 = _txr_mem()
    t0 = _txr_time.perf_counter_ns()
    rv = _orig_lc_prime(self, *args, **kwargs)
    dt_ms = (_txr_time.perf_counter_ns() - t0) / 1e6
    u1, a1 = _txr_mem()
    _TXR_REC["init_prime_ms"] = round(dt_ms, 3)
    _TXR_REC["prime_mem_delta_mib"] = round(u1 - u0, 3) if (u0 is not None and u1 is not None) else None
    _TXR_REC["prime_torch_delta_mib"] = round(a1 - a0, 3) if (a0 is not None and a1 is not None) else None
    hv = getattr(getattr(self._backend, "_handle", None), "value", None)
    _TXR_REC["prime_handle_nonzero"] = bool(hv)
    return rv
_txr_lc.LinkCheckSession.init_and_prime = _wrap_lc_prime

_orig_lc_run = _txr_lc.LinkCheckSession._run
def _wrap_lc_run(self, window, step, layers, *args, **kwargs):
    rv = _orig_lc_run(self, window, step, layers, *args, **kwargs)
    _TXR_REC["batch_calls"].append({
        "step": step, "tier": kwargs.get("tier"), "cmd_id": kwargs.get("cmd_id"),
        "seg": _txr_Path(kwargs["segment_dir"]).name if kwargs.get("segment_dir") is not None else None,
        "layers": [{"id": s.layer_id, "name": s.name, "rounds": s.rounds, "flags": s.flags} for s in layers],
        "res": dict(rv) if isinstance(rv, dict) else rv,
    })
    return rv
_txr_lc.LinkCheckSession._run = _wrap_lc_run

_orig_lc_close = _txr_lc.LinkCheckSession.close
def _wrap_lc_close(self, *args, **kwargs):
    _TXR_REC["destroy_count"] += 1
    u0, _ = _txr_mem()
    t0 = _txr_time.perf_counter_ns()
    try:
        rv = _orig_lc_close(self, *args, **kwargs)
        _TXR_REC["destroy_ok"] = True
        return rv
    except Exception as exc:
        _TXR_REC["destroy_ok"] = False
        _TXR_REC["destroy_err"] = repr(exc)[:160]
        raise
    finally:
        _TXR_REC["destroy_ms"] = round((_txr_time.perf_counter_ns() - t0) / 1e6, 3)
        u1, _ = _txr_mem()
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
        "  if any(k in c for k in ('pretrain_omni','torchrun','launch_omni_')): left.append(int(pid))\n"
        "tl=sum(1 for root in Path('/tmp').glob('tilexr-link-*') for p in root.rglob('*') if p.is_file())\n"
        "print('BP'); print(json.dumps({'host':os.uname().nodename.split('.')[0],'ip':ip,'idle':idle,'leftover':left,'tmp_link_count':tl})); print('EP')\n"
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
            return idx, {"ok": False, "l1": node_l1.get(idx, ""), "err": str(exc)[:100]}
        return idx, {"ok": False, "l1": node_l1.get(idx, ""), "rc": r.returncode}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(vc_hosts)) as ex:
        return dict(ex.map(one, enumerate(vc_hosts)))


def _worker_idle_and_tmp(worker_ips):
    my_ip = _local_eth0_ip()
    code = (
        "import json, os, subprocess\n"
        "from pathlib import Path\n"
        "smi=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10).stdout\n"
        "idle=sum(1 for l in smi.splitlines() if 'No running processes found in NPU' in l)\n"
        "me=os.getpid(); left=[]\n"
        "for pid in os.listdir('/proc'):\n"
        "  if not pid.isdigit() or int(pid)==me: continue\n"
        "  try: c=open(f'/proc/{pid}/cmdline','rb').read().replace(b'\\x00',b' ').decode('utf-8','replace')\n"
        "  except OSError: continue\n"
        "  if any(k in c for k in ('pretrain_omni','torchrun','launch_omni_')): left.append(int(pid))\n"
        "tl=sum(1 for root in Path('/tmp').glob('tilexr-link-*') for p in root.rglob('*') if p.is_file())\n"
        "print('BC'); print(json.dumps({'host':os.uname().nodename.split('.')[0],'idle':idle,'leftover':left,'tmp_link_count':tl})); print('EC')\n"
    )
    def one(it):
        idx, ip = it
        av = ["python3", "-B", "-"] if ip == my_ip else _ssh_argv(ip, "python3 -B -")
        r = subprocess.run(av, input=code, capture_output=True, text=True, timeout=25)
        so = (r.stdout or "").replace("\r", "")
        if "BC\n" in so and "EC" in so:
            return str(idx), {"ok": True, **json.loads(so.split("BC\n", 1)[1].split("EC", 1)[0].strip())}
        return str(idx), {"ok": False, "rc": r.returncode}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(worker_ips)) as ex:
        return dict(ex.map(one, list(enumerate(worker_ips))))


def _install_verify(worker_ips, py_bin, whl_path: str):
    my_ip = _local_eth0_ip()
    code = (
        "import hashlib, json, subprocess, sys\n"
        f"r=subprocess.run([{py_bin!r},'-m','pip','install','--no-deps','--force-reinstall',{whl_path!r}],capture_output=True,text=True,timeout=120)\n"
        "if r.returncode!=0: print('BI'); print(json.dumps({'ok':False,'err':(r.stderr or '')[-180:]})); print('EI'); sys.exit(0)\n"
        f"c=subprocess.run([{py_bin!r},'-B','-c','import hashlib,json,importlib.metadata as md,tilexr_straggler; from tilexr_straggler._libs import probe_lib_path; from pathlib import Path; ld=Path(tilexr_straggler.__file__).parent/\"lib\"; lc=ld/\"libtile-comm.so\"; ll=ld/\"libtilexr-link.so\"; po=ld/\"tilexr/kernels/tilexr_alltoall_a5_probe_kernel.o\"; print(json.dumps({{\"ver\":md.version(\"tilexr-straggler\"),\"lc_sha12\":hashlib.sha256(lc.read_bytes()).hexdigest()[:12],\"ll_size\":ll.stat().st_size,\"ll_sha12\":hashlib.sha256(ll.read_bytes()).hexdigest()[:12],\"po_sha12\":hashlib.sha256(po.read_bytes()).hexdigest()[:12],\"plib\":str(probe_lib_path())}}))'],capture_output=True,text=True,timeout=20)\n"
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


def _slice_rt(idxs, out_path: Path):
    rt = json.loads(Path("/user/config/jobstart_hccl.json").read_bytes())
    by_rank = {int(str(d["rank_id"])): d for d in rt.get("rank_list", [])}
    out_rl = []
    rid = 0
    for wi in idxs:
        for lr in range(8):
            nd = dict(by_rank[wi * 8 + lr])
            nd["rank_id"] = str(rid)
            out_rl.append(nd)
            rid += 1
    rt_sub = dict(rt)
    rt_sub["rank_count"] = str(len(out_rl))
    rt_sub["rank_list"] = out_rl
    out_path.write_text(json.dumps(rt_sub), encoding="utf-8")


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


def _pct(vals, q):
    s = sorted(vals)
    if not s:
        return 0.0
    pos = (len(s) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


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


def _cmp_map(a, b):
    ks = sorted(set(a) & set(b))
    mm = [k for k in ks if a[k] != b[k]]
    return {"compared": len(ks), "mismatch": len(mm), "mm_steps": mm[:5]}


def _root_scatter_check(cap_dir: Path):
    if not cap_dir.is_dir():
        return {"cap_exists": False, "root_batch0_count": 0, "root_rank_clock_count": 0}
    return {
        "cap_exists": True,
        "root_batch0_count": len(list(cap_dir.glob("batch0-rank*.json"))),
        "root_rank_clock_count": len(list(cap_dir.glob("rank*/clock.json"))),
    }


def _analyze_seg(seg_dir: Path, cli_ip: str, py_bin: str, world_size: int, run_pf: bool):
    sj = json.loads((seg_dir / "segment.json").read_text(encoding="utf-8"))
    tars = sorted(seg_dir.glob("host_*.tar"))
    sums = sorted(seg_dir.glob("host_*.node_summary.json"))
    for _ in range(40):
        if len(sums) >= len(tars) and len(tars) > 0:
            break
        time.sleep(0.5)
        sums = sorted(seg_dir.glob("host_*.node_summary.json"))
    lsums = sorted(seg_dir.glob("host_*.link_summary.json"))
    loose_ranks = len([p for p in seg_dir.iterdir() if p.name.startswith("rank")])

    dropped = sampled_out = ustar_bad = 0
    magics, shifts, cal_lens, pause_ms = set(), set(), set(), []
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
                    ls = cj.get("last_segment")
                    if isinstance(ls, dict) and ls.get("pause_ms") is not None:
                        pause_ms.append(float(ls["pause_ms"]))

    # Analyze link_summary.json bundle + 56-pair 64P matrix + OWD negatives
    owd_total = 0
    owd_neg = 0
    owd_min_ns = None
    pair_owds = {}
    bundle_ok = None
    link_cli = None
    matrix_q = None
    if lsums:
        bchecks = []
        rank_host = {}
        for lp in lsums:
            lo = json.loads(lp.read_text(encoding="utf-8"))
            ranks = lo.get("ranks") or []
            bchecks.append(lo.get("schema") == "tilexr_link_summary.v1" and lo.get("format") == "host_bundle" and lo.get("complete") is True and len(ranks) == 8)
            for idx, h in enumerate(lo.get("server_of_domain_rank") or []):
                rank_host[idx] = str(h)
            for rep in ranks:
                src_dr = int(rep.get("domain_rank", -1))
                src_h = rank_host.get(src_dr, str(rep.get("host", f"dr{src_dr}")))
                for _, ld in (rep.get("layers") or {}).items():
                    nm = str(ld.get("name", ""))
                    for ps, ov in (ld.get("peer_owd_ns") or {}).items():
                        fv = float(ov)
                        owd_total += 1
                        if fv < 0:
                            owd_neg += 1
                        if owd_min_ns is None or fv < owd_min_ns:
                            owd_min_ns = fv
                        if nm == "64P":
                            dst_h = rank_host.get(int(ps), f"dr{ps}")
                            if src_h != dst_h:
                                pair_owds.setdefault(f"{src_h[:8]}->{dst_h[:8]}", []).append(fv)
        bundle_ok = (len(bchecks) == world_size // 8 and all(bchecks))
        if pair_owds:
            meds_us = [statistics.median(vs) / 1e3 for vs in pair_owds.values()]
            p25 = _pct(meds_us, 0.25)
            thr = max(p25 * 1.45, p25 + 300.0)
            above = sorted([[k, round(statistics.median(vs) / 1e3, 2)] for k, vs in pair_owds.items() if statistics.median(vs) / 1e3 > thr], key=lambda x: -x[1])
            matrix_q = {
                "n_pairs": len(meds_us),
                "min_us": round(min(meds_us), 2), "p10_us": round(_pct(meds_us, 0.10), 2),
                "p25_us": round(p25, 2), "p50_us": round(_pct(meds_us, 0.50), 2),
                "p75_us": round(_pct(meds_us, 0.75), 2), "p90_us": round(_pct(meds_us, 0.90), 2),
                "max_us": round(max(meds_us), 2),
                "p25_x145_us": round(p25 * 1.45, 2), "thr_us": round(thr, 2),
                "n_above_thr": len(above), "top_above_thr": above[:8],
            }
        rc_l, out_l, err_l = _run_cli(cli_ip, py_bin, ["analyze-link", str(seg_dir)], timeout=90)
        if rc_l == 0:
            parsed = json.loads(out_l.strip())
            d0 = parsed["domains"][0] if parsed.get("domains") else {}
            an = d0.get("analysis") or {}
            link_cli = {
                "rc": rc_l, "status": parsed.get("status"), "healthy": parsed.get("healthy"),
                "complete": d0.get("complete"), "n_present": len(d0.get("present_ranks") or []),
                "step": d0.get("step"), "tier": d0.get("tier"),
                "fault_class": an.get("fault_class"),
                "suspects": [str(s)[:8] for s in (an.get("suspects") or [])],
                "direction": an.get("direction"), "evidence": an.get("evidence"),
            }
        else:
            link_cli = {"rc": rc_l, "err": err_l[-160:]}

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
        "seg": seg_dir.name, "steps": sj.get("steps"), "loose_ranks": loose_ranks,
        "n_tars": len(tars), "n_sums": len(sums), "n_lsums": len(lsums), "bundle_ok": bundle_ok,
        "ustar_bad": ustar_bad, "magics": sorted(magics), "shifts": sorted(shifts),
        "dropped": dropped, "sampled_out": sampled_out, "cal_lens": sorted(cal_lens),
        "pause_ms": _mm(pause_ms, 3),
        "owd_total": owd_total, "owd_neg": owd_neg,
        "owd_min_us": round(owd_min_ns / 1e3, 2) if owd_min_ns is not None else None,
        "matrix_64p": matrix_q, "analyze_link": link_cli,
        "analyze_hccl_rc": rc_an, "analyze_hccl_status": m.group(1) if m else "",
        "perfetto": pf,
    }


def _summarize_meta(meta_dir: Path, world_size: int):
    rfiles = sorted(meta_dir.glob("rank*.json"))
    if not rfiles:
        return {"n_ranks": 0}
    recs = [json.loads(p.read_text(encoding="utf-8")) for p in rfiles]
    r0 = next((r for r in recs if r.get("domain_rank") == 0), recs[0])
    by_call = {}
    for r in recs:
        for c in r.get("batch_calls") or []:
            k = (c.get("step"), c.get("tier"), c.get("seg"))
            by_call.setdefault(k, []).append(c)
    calls = []
    for (step, tier, seg), items in sorted(by_call.items(), key=lambda x: x[0][0] or 0):
        rl = [i.get("res") or {} for i in items]
        bw = [float(x["batch_wall_ns"]) / 1e6 for x in rl if isinstance(x.get("batch_wall_ns"), (int, float))]
        calls.append({
            "step": step, "tier": tier, "seg": seg, "n_ranks": len(items),
            "status_codes": sorted({x.get("status_code") for x in rl}),
            "executed_layers": sorted({x.get("executed_layers") for x in rl}),
            "record_counts": sorted({x.get("record_count") for x in rl}),
            "batch_wall_ms": _mm(bw, 3),
            "layers": items[0].get("layers"),
        })
    return {
        "n_ranks": len(recs), "expected": world_size,
        "ts_default_profiles": sorted({str(r.get("ts_default_profile")) for r in recs}),
        "init_flags_seen": sorted({str(r.get("init_flags_seen")) for r in recs}),
        "all_instantiated": all(r.get("link_instantiated") for r in recs),
        "all_handle_nonzero": all(r.get("prime_handle_nonzero") for r in recs),
        "prime_count_set": sorted({int(r.get("init_prime_count") or 0) for r in recs}),
        "destroy_count_set": sorted({int(r.get("destroy_count") or 0) for r in recs}),
        "destroy_ok_count": sum(1 for r in recs if r.get("destroy_ok") is True),
        "init_prime_ms": _mm([float(r["init_prime_ms"]) for r in recs if isinstance(r.get("init_prime_ms"), (int, float))], 3),
        "destroy_ms": _mm([float(r["destroy_ms"]) for r in recs if isinstance(r.get("destroy_ms"), (int, float))], 3),
        "entry_mem_used_mib": _mm([float(r["entry_mem_used_mib"]) for r in recs if isinstance(r.get("entry_mem_used_mib"), (int, float))], 2),
        "prime_mem_delta_mib": _mm([float(r["prime_mem_delta_mib"]) for r in recs if isinstance(r.get("prime_mem_delta_mib"), (int, float))], 3),
        "destroy_mem_freed_mib": _mm([float(r["destroy_mem_freed_mib"]) for r in recs if isinstance(r.get("destroy_mem_freed_mib"), (int, float))], 3),
        "plan_layers": (r0.get("plan") or {}).get("layers"),
        "plan_prime_count": (r0.get("plan") or {}).get("all_prime_count"),
        "calls": calls,
        "dyn_events_r0": r0.get("dyn_events"),
    }


def _run_round(cfg, tag, enable_tilexr, iters, step_every, seg_steps, seg_keep, port, base_dir: Path, rt_path: Path, worker_ips, my_ip, py_bin, plib):
    psrc = cfg["pangu_source"]
    run_dir = base_dir / tag
    log_dir = run_dir / "logs"
    cap_dir = run_dir / "capture"
    meta_dir = run_dir / "meta"
    if run_dir.exists():
        shutil.rmtree(run_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    if enable_tilexr:
        meta_dir.mkdir(parents=True, exist_ok=True)

    extra_args = list(cfg["pangu_args"]) + ["--train-iters", str(iters), "--seed", "42", "--log-interval", "1"]
    if enable_tilexr:
        extra_args += ["--enable-tilexr", "--tilexr-capture-dir", str(cap_dir), "--tilexr-probe-step-every", str(step_every)]

    ascend_keys = ("LD_LIBRARY_PATH", "ASCEND_HOME_PATH", "ASCEND_TOOLKIT_HOME", "ASCEND_OPP_PATH", "ASCEND_CUSTOM_OPP_PATH", "ATB_HOME_PATH", "ASCEND_AICPU_PATH", "TOOLCHAIN_HOME", "PATH")
    ascend_exports = [f"export {k}={shlex.quote(os.environ[k])}" for k in ascend_keys if os.environ.get(k)]
    base_py = os.environ.get("PYTHONPATH", "")
    full_py = f"{psrc}:{base_py}" if base_py else psrc

    base_lines = [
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
    ]
    if enable_tilexr:
        base_lines.append(OBSERVER_WRAPPER)
    base_lines += [
        "sys.argv=['PanGu.entrypoints.pretrain_omni']+sys.argv[1:]",
        "runpy.run_module('PanGu.entrypoints.pretrain_omni',run_name='__main__')",
    ]
    lpy_body = "\n".join(base_lines)

    abort_evt = threading.Event()
    t0 = time.monotonic()

    def launch(it):
        nr, ip = it
        lf = log_dir / f"node{nr}.log"
        lt = cfg["local_tmp_root"]
        plog = f"{lt}/plog/{base_dir.name}_{tag}/n{nr}"
        pyc = f"{lt}/pycache/{base_dir.name}_{tag}/n{nr}"
        lpy = f"{lt}/launch_omni_{base_dir.name}_{tag}_n{nr}.py"
        lines = [
            "set -uo pipefail",
            f"mkdir -p {plog!r} {pyc!r} {str(log_dir)!r}" + (f" {str(meta_dir)!r}" if enable_tilexr else ""),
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
            f"cat <<'EOF_TXR_P0' > {lpy!r}",
            lpy_body,
            "EOF_TXR_P0",
        ]
        if enable_tilexr:
            lines += [
                f"export LD_PRELOAD={plib!r}",
                f"export TXR_P0_META_DIR={shlex.quote(str(meta_dir))}",
                f"export TXR_P0_SEG_STEPS={seg_steps}",
                f"export TXR_P0_SEG_KEEP={seg_keep}",
            ]
        lines += [
            "env | grep -E '^(LD_PRELOAD|TILEXR_|IBV_|RDMAV_|PANGU_TILEXR_)' | sort > " + shlex.quote(str(log_dir / f"env{nr}.txt")) + " || true",
            f"{shlex.quote(str(Path(py_bin).parent / 'torchrun'))} --nnodes={len(worker_ips)} --nproc_per_node=8 --node_rank={nr} --master_addr={worker_ips[0]} --master_port={port} {shlex.quote(lpy)} " + " ".join(shlex.quote(str(x)) for x in extra_args) + f" >{shlex.quote(str(lf))} 2>&1",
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
                try:
                    os.killpg(p.pid, signal.SIGTERM)
                except OSError:
                    pass
                time.sleep(1.5)
                if p.poll() is None:
                    try:
                        os.killpg(p.pid, signal.SIGKILL)
                    except OSError:
                        pass
                pat = f"[l]aunch_omni_{base_dir.name}_{tag}_n{nr}"
                if ip == my_ip:
                    subprocess.run(["pkill", "-9", "-f", pat], capture_output=True, text=True, timeout=10)
                else:
                    subprocess.run(_ssh_argv(ip, f"pkill -9 -f {shlex.quote(pat)} || true"), capture_output=True, text=True, timeout=10)
                break
            time.sleep(0.5)
        if rc == 0:
            rc = p.returncode
        if rc != 0:
            abort_evt.set()
        return str(nr), rc

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(worker_ips)) as ex:
        node_rcs = dict(ex.map(launch, list(enumerate(worker_ips))))
    wall_s = round(time.monotonic() - t0, 2)
    all_ok = all(v == 0 for v in node_rcs.values())

    envs = [(log_dir / f"env{nr}.txt").read_text(encoding="utf-8").splitlines() if (log_dir / f"env{nr}.txt").is_file() else [] for nr in range(len(worker_ips))]
    loss_node, losses, lrs, times = _parse_losses_lr(log_dir, len(worker_ips))
    all_ms = [ms for _, ms in times]
    steady_ms = [ms for it, ms in times if it > 5]
    segs = []
    meta_sum = None
    scatter = None
    seg0_dir = None
    if enable_tilexr and all_ok:
        time.sleep(2.5)
        scatter = _root_scatter_check(cap_dir)
        meta_sum = _summarize_meta(meta_dir, len(worker_ips) * 8)
        sroot = cap_dir / "segments"
        if sroot.is_dir():
            sdirs = sorted(sd for ident in sroot.iterdir() if ident.is_dir() for sd in ident.iterdir() if sd.is_dir() and (sd / "segment.json").is_file())
            if sdirs:
                seg0_dir = str(sdirs[0])
            for i, sd in enumerate(sdirs):
                segs.append(_analyze_seg(sd, worker_ips[0], py_bin, len(worker_ips) * 8, run_pf=(i == 0)))
    err_tail = []
    if not all_ok:
        for nr in range(len(worker_ips)):
            fp = log_dir / f"node{nr}.log"
            if not fp.is_file():
                continue
            hits = [l.strip()[:160] for l in fp.read_text(encoding="utf-8", errors="replace").splitlines() if any(k in l for k in ("Traceback", "ValueError:", "RuntimeError:", "AssertionError:", "Error:"))][-3:]
            if hits:
                err_tail.append(f"[n{nr}] " + " | ".join(hits))
    return {
        "tag": tag, "enable_tilexr": enable_tilexr, "all_ok": all_ok, "wall_s": wall_s,
        "node_rcs": node_rcs, "port": port, "env0": envs[0],
        "env_check_ok": (all(len(e) == 1 and e[0].startswith("LD_PRELOAD=") for e in envs) if enable_tilexr else all(len(e) == 0 for e in envs)),
        "loss_node": loss_node, "loss_count": len(losses), "lr_count": len(lrs),
        "_losses": losses, "_lrs": lrs,
        "times_all": _stats(all_ms, 3), "times_steady_gt5": _stats(steady_ms, 3),
        "slow_its_ge600": [[it, round(ms, 1)] for it, ms in times if ms >= 600.0],
        "root_scatter": scatter, "meta": meta_sum, "segs": segs, "seg0_dir": seg0_dir,
        "err_tail": err_tail,
    }


def main():
    rcfg = json.loads(sys.argv[1])
    whl_path = rcfg["whl_path"]
    assert hashlib.sha256(Path(whl_path).read_bytes()).hexdigest() == rcfg["expected_sha"]

    vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
    pre16 = _probe_hosts(vc)
    target_l1 = rcfg["target_l1_prefix"]
    preferred = list(rcfg["preferred_indices"])
    idle_in_sp = sorted(i for i, v in pre16.items() if v.get("ok") and v.get("idle") == 8 and not v.get("leftover") and v.get("l1") == target_l1 and v.get("ip"))

    if all(i in idle_in_sp for i in preferred):
        chosen = preferred
    elif len(idle_in_sp) >= 8:
        chosen = idle_in_sp[:8]
    else:
        print("BP0")
        print(json.dumps({"aborted": "insufficient_idle_in_sp", "target_l1": target_l1, "idle_in_sp": idle_in_sp, "pre16": {str(k): {"l1": v.get("l1"), "idle": v.get("idle"), "left": len(v.get("leftover") or [])} for k, v in sorted(pre16.items())}}))
        print("EP0")
        return

    my_ip = _local_eth0_ip()
    worker_ips = [pre16[i]["ip"] for i in chosen]
    py_bin = rcfg["python_bin"]

    w_inst = _install_verify(worker_ips, py_bin, whl_path)
    if not all(v.get("ok") and v.get("ver") == "0.2.12" and v.get("ll_size") == 67816 and v.get("ll_sha12") == rcfg["expected_ll_sha12"] and v.get("po_sha12") == rcfg["expected_po_sha12"] for v in w_inst.values()):
        print("BP0"); print(json.dumps({"aborted": "install_verify_fail", "chosen": chosen, "w_inst": w_inst})); print("EP0"); return
    plib = str(w_inst["0"]["plib"])

    ws = Path(rcfg["ws_root"])
    cfg = json.loads((ws / "runs/pangu32p-big24l-r2/cfg.json").read_text(encoding="utf-8"))
    cfg["local_tmp_root"] = rcfg["local_tmp_root"]
    base_dir = Path(rcfg["run_root"])
    base_dir.mkdir(parents=True, exist_ok=True)
    rt_sub = base_dir / "jobstart_hccl_sub.json"
    _slice_rt(chosen, rt_sub)

    iters = int(rcfg.get("train_iters", 60))
    step_every = int(rcfg.get("step_every", 10))
    seg_steps = int(rcfg.get("segment_steps", 2))
    seg_keep = int(rcfg.get("segment_keep", 8))

    out = {"chosen_indices": chosen, "target_l1": target_l1, "world_size": 64, "w_inst_0": w_inst.get("0"), "train_iters": iters, "step_every": step_every, "segment_steps": seg_steps, "segment_keep": seg_keep}

    a1 = _run_round(cfg, "A1_nowhl", False, iters, step_every, seg_steps, seg_keep, _pick_free_port(31650), base_dir, rt_sub, worker_ips, my_ip, py_bin, plib)
    if not a1["all_ok"]:
        out["a1"] = {k: v for k, v in a1.items() if not k.startswith("_")}
        out["post_idle_w"] = _worker_idle_and_tmp(worker_ips)
        print("BP0"); print(json.dumps(out)); print("EP0"); return

    pre_c = _worker_idle_and_tmp(worker_ips)
    if not all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") for v in pre_c.values()):
        out["aborted"] = "not_idle_before_c"; out["pre_c"] = pre_c
        out["a1"] = {k: v for k, v in a1.items() if not k.startswith("_")}
        print("BP0"); print(json.dumps(out)); print("EP0"); return
    c1 = _run_round(cfg, "C_v0212_core3", True, iters, step_every, seg_steps, seg_keep, _pick_free_port(31680), base_dir, rt_sub, worker_ips, my_ip, py_bin, plib)
    c1["tmp_after"] = _worker_idle_and_tmp(worker_ips)
    c1["tmp_link_total"] = sum(int(v.get("tmp_link_count", 0)) for v in c1["tmp_after"].values())
    if not c1["all_ok"]:
        out["a1"] = {k: v for k, v in a1.items() if not k.startswith("_")}
        out["c1"] = {k: v for k, v in c1.items() if not k.startswith("_")}
        print("BP0"); print(json.dumps(out)); print("EP0"); return

    pre_a2 = c1["tmp_after"]
    if not all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") for v in pre_a2.values()):
        out["aborted"] = "not_idle_before_a2"
        out["a1"] = {k: v for k, v in a1.items() if not k.startswith("_")}
        out["c1"] = {k: v for k, v in c1.items() if not k.startswith("_")}
        print("BP0"); print(json.dumps(out)); print("EP0"); return
    a2 = _run_round(cfg, "A2_nowhl", False, iters, step_every, seg_steps, seg_keep, _pick_free_port(31710), base_dir, rt_sub, worker_ips, my_ip, py_bin, plib)

    loss_cmp = {
        "C_vs_A1_loss": _cmp_map(a1["_losses"], c1["_losses"]),
        "C_vs_A1_lr": _cmp_map(a1["_lrs"], c1["_lrs"]),
        "A2_vs_A1_loss": _cmp_map(a1["_losses"], a2["_losses"]),
        "A2_vs_A1_lr": _cmp_map(a1["_lrs"], a2["_lrs"]),
    }
    overhead = None
    if a1["times_steady_gt5"] and c1["times_steady_gt5"] and a2["times_steady_gt5"]:
        bmed = 0.5 * (a1["times_steady_gt5"]["median"] + a2["times_steady_gt5"]["median"])
        bmean = 0.5 * (a1["times_steady_gt5"]["mean"] + a2["times_steady_gt5"]["mean"])
        overhead = {
            "base_med_ms": round(bmed, 3), "base_mean_ms": round(bmean, 3),
            "c_med_ms": c1["times_steady_gt5"]["median"], "c_mean_ms": c1["times_steady_gt5"]["mean"],
            "med_pct": round((c1["times_steady_gt5"]["median"] - bmed) / bmed * 100.0, 3),
            "mean_pct": round((c1["times_steady_gt5"]["mean"] - bmean) / bmean * 100.0, 3),
            "drift_a2_vs_a1_med_pct": round((a2["times_steady_gt5"]["median"] - a1["times_steady_gt5"]["median"]) / a1["times_steady_gt5"]["median"] * 100.0, 3),
            "drift_a2_vs_a1_mean_pct": round((a2["times_steady_gt5"]["mean"] - a1["times_steady_gt5"]["mean"]) / a1["times_steady_gt5"]["mean"] * 100.0, 3),
        }

    post16 = _probe_hosts(vc)
    post_w = _worker_idle_and_tmp(worker_ips)
    out.update({
        "a1": {k: v for k, v in a1.items() if not k.startswith("_")},
        "c1": {k: v for k, v in c1.items() if not k.startswith("_") and k != "tmp_after"},
        "a2": {k: v for k, v in a2.items() if not k.startswith("_")},
        "loss_cmp": loss_cmp, "overhead": overhead,
        "post_idle_w": post_w,
        "post_ok_w": all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") and int(v.get("tmp_link_count", 0)) == 0 for v in post_w.values()),
        "post_16_all_idle": all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") for v in post16.values()) and len(post16) == 16,
        "post_16_map": {str(k): {"l1": v.get("l1"), "idle": v.get("idle"), "left": len(v.get("leftover") or [])} for k, v in sorted(post16.items())},
        "run_root": str(base_dir),
    })
    (base_dir / "p0_summary.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    if len(json.dumps(out)) > 26000:
        out["post_idle_w"] = {k: {"idle": v.get("idle"), "left": len(v.get("leftover") or []), "tl": v.get("tmp_link_count")} for k, v in out["post_idle_w"].items()}
    print("BP0"); print(json.dumps(out)); print("EP0")


if __name__ == "__main__":
    main()
'''


def _clean(t: object, lim: int = 300) -> str:
    s = CTRL_RE.sub("?", str(t).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= lim else s[:lim] + "...[trunc]"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding="utf-8"))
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
        input=REMOTE_P0.encode("utf-8"), capture_output=True, timeout=780, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BP0\n" in so and "\nEP0" in so:
        sys.stdout.write(so.split("BP0\n", 1)[1].split("\nEP0", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
