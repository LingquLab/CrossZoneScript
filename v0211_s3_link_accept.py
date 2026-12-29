#!/usr/bin/env python3
"""Step 3 for v0.2.11 (29865115) Phase 2B on single-SP 32P Ascend 950DT: Cases L0, L1 (full7), L2 (core3 + CLOS6 Tier 2)."""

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

REMOTE_S3 = r'''#!/usr/bin/env python3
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
ENV_UNSET = [
    "IBV_DRIVERS", "RDMAV_DRIVERS", "TILEXR_RDMA_MODE", "TILEXR_RDMA_FALLBACK_NDR",
    "TILEXR_RDMA_DEVICE", "TILEXR_RDMA_PORT", "TILEXR_RDMA_GID_INDEX", "TILEXR_RDMA_DB_MODE",
    "TILEXR_RDMA_DMA_MODE", "TILEXR_CLOCK_INTER_POD_BACKEND", "TILEXR_CLOCK_TRANSPORT",
    "TILEXR_COMM_ID", "TILEXR_IPC_PID_MODE", "TILEXR_CLOCK_DRIFT_TRACK",
    "TILEXR_CLOCK_DRIFT_WINDOW_US", "TILEXR_HCCL_PROBE_EVERY",
    "TILEXR_HCCL_PROBE_TIME_SHIFT", "TILEXR_HCCL_PROBE_FORMAT",
    "TILEXR_HCCL_PROBE_STEP_EVERY", "PANGU_TILEXR_CAPTURE_DIR",
    "TILEXR_DYNAMIC_SYNC_INTERVAL", "TILEXR_DYNAMIC_RECALIBRATE_EVERY_STEPS",
    "TILEXR_SAMPLE_STRIDE", "TILEXR_SAMPLE_KEEP_FIRST",
    "TILEXR_SEGMENT_STEPS", "TILEXR_SEGMENT_KEEP", "TILEXR_SEGMENT_BUNDLE_TAR",
    "TILEXR_PROBE_SEGMENTED", "TILEXR_HCCL_PROBE_SEGMENTED",
    "TILEXR_LINK_ENDPOINT",
]

LINK_WRAPPER_TMPL = r"""
import json as _txr_json, os as _txr_os, time as _txr_time
from pathlib import Path as _txr_Path
import tilexr_straggler as _txr_pkg
import tilexr_straggler.training as _txr_tr
import tilexr_straggler.segments as _txr_sg
import tilexr_straggler.link_check as _txr_lc

_TXR_MODE = _txr_os.environ["TXR_L_MODE"]
_TXR_META_DIR = _txr_Path(_txr_os.environ["TXR_L_META_DIR"])
_TXR_MIB = float(1024 * 1024)
_TXR_LREC = {
    "mode": _TXR_MODE, "rank": None, "domain_rank": None, "link_instantiated": False,
    "link_so_loaded_at_entry": False, "entry_mem_used_mib": None, "entry_mem_free_mib": None,
    "entry_mem_total_mib": None, "entry_torch_alloc_mib": None,
    "init_prime_ms": None, "prime_handle_nonzero": None,
    "prime_mem_before_used_mib": None, "prime_mem_after_used_mib": None,
    "prime_mem_delta_mib": None, "prime_torch_delta_mib": None,
    "destroy_ok": None, "destroy_ms": None, "destroy_err": None,
    "destroy_mem_freed_mib": None, "plan": None,
    "batch_calls": [], "summaries": [], "seg_calls": [], "dyn_events": [],
    "seen_link_summary_files": {},
}

def _txr_mem():
    try:
        import torch
        free_b, total_b = torch.npu.mem_get_info()
        alloc_b = torch.npu.memory_allocated()
        return (total_b - free_b) / _TXR_MIB, free_b / _TXR_MIB, total_b / _TXR_MIB, alloc_b / _TXR_MIB
    except Exception:
        return None, None, None, None

def _txr_has_link_so():
    try:
        return "libtilexr-link.so" in _txr_Path("/proc/self/maps").read_text(encoding="utf-8", errors="ignore")
    except Exception:
        return False

def _txr_save(name):
    try:
        _TXR_META_DIR.mkdir(parents=True, exist_ok=True)
        p = _TXR_META_DIR / name
        tmp = _TXR_META_DIR / (name + ".tmp")
        tmp.write_text(_txr_json.dumps(_TXR_LREC), encoding="utf-8")
        _txr_os.replace(str(tmp), str(p))
    except Exception:
        pass

_orig_ts = _txr_tr.training_session
def _wrap_ts(*args, **kwargs):
    if _TXR_MODE == "l1":
        kwargs["segment_steps"] = 5
        kwargs["segment_keep"] = 4
        kwargs["link_check_profile"] = "full7"
    elif _TXR_MODE == "l2":
        kwargs["segment_steps"] = 5
        kwargs["segment_keep"] = 2
        kwargs["link_check_profile"] = "core3"
    return _orig_ts(*args, **kwargs)
_txr_tr.training_session = _wrap_ts
_txr_pkg.training_session = _wrap_ts

_orig_sg_init = _txr_sg.Segments.__init__
def _wrap_sg_init(self, *args, **kwargs):
    _orig_sg_init(self, *args, **kwargs)
    _TXR_LREC["rank"] = self.window.rank
    _TXR_LREC["link_so_loaded_at_entry"] = _txr_has_link_so()
    u, f, t, a = _txr_mem()
    _TXR_LREC["entry_mem_used_mib"] = u
    _TXR_LREC["entry_mem_free_mib"] = f
    _TXR_LREC["entry_mem_total_mib"] = t
    _TXR_LREC["entry_torch_alloc_mib"] = a
_txr_sg.Segments.__init__ = _wrap_sg_init

_orig_sg_close = _txr_sg.Segments.close
def _wrap_sg_close(self, *args, **kwargs):
    seg_no = self.number
    steps_snap = list(self.steps)
    allow_ctrl = kwargs.get("allow_control", True)
    rv = _orig_sg_close(self, *args, **kwargs)
    lt = getattr(self, "_last_target", None)
    lsf = sorted(p.name for p in lt.glob("host_*.link_summary.json")) if lt is not None and lt.is_dir() else []
    _TXR_LREC["seg_calls"].append({
        "seg": seg_no, "steps": steps_snap, "allow_control": allow_ctrl,
        "dyn_count": len(self.window._clock_info.get("dynamic_events") or []),
        "lsf_immediate": lsf,
    })
    return rv
_txr_sg.Segments.close = _wrap_sg_close

_orig_sg_shutdown = _txr_sg.Segments.shutdown
def _wrap_sg_shutdown(self, *args, **kwargs):
    rv = _orig_sg_shutdown(self, *args, **kwargs)
    _TXR_LREC["dyn_events"] = list(self.window._clock_info.get("dynamic_events") or [])
    _TXR_LREC["last_segment"] = self.window._clock_info.get("last_segment")
    if _TXR_MODE == "l0" and self.window.rank == 0:
        _txr_save("l0_r0.json")
    return rv
_txr_sg.Segments.shutdown = _wrap_sg_shutdown

_orig_lc_init = _txr_lc.LinkCheckSession.__init__
def _wrap_lc_init(self, domain_plan, *args, **kwargs):
    _orig_lc_init(self, domain_plan, *args, **kwargs)
    _TXR_LREC["link_instantiated"] = True
    _TXR_LREC["domain_rank"] = int(domain_plan.domain_rank)
    _TXR_LREC["rank"] = int(domain_plan.domain_global_ranks[domain_plan.domain_rank])
    if domain_plan.domain_rank == 0:
        _TXR_LREC["plan"] = {
            "pod": domain_plan.pod, "domain_id": domain_plan.domain_id,
            "domain_size": domain_plan.domain_size,
            "domain_global_ranks": list(domain_plan.domain_global_ranks),
            "server_of_dr": list(domain_plan.server_of_domain_rank),
            "chassis_of_dr": list(domain_plan.chassis_of_domain_rank),
            "layers": [{"layer_id": s.layer_id, "kind": s.layer_kind, "name": s.name, "group_size": s.group_size, "flags": s.flags, "cross_chassis": s.cross_chassis} for s in domain_plan.layers],
            "all_prime_layers": [{"layer_id": s.layer_id, "kind": s.layer_kind, "name": s.name, "group_size": s.group_size, "flags": s.flags, "cross_chassis": s.cross_chassis} for s in domain_plan.all_prime_layers],
        }
_txr_lc.LinkCheckSession.__init__ = _wrap_lc_init

_orig_lc_prime = _txr_lc.LinkCheckSession.init_and_prime
def _wrap_lc_prime(self, *args, **kwargs):
    u0, _, _, a0 = _txr_mem()
    t0 = _txr_time.perf_counter_ns()
    try:
        rv = _orig_lc_prime(self, *args, **kwargs)
    except Exception as exc:
        _TXR_LREC["init_prime_err"] = repr(exc)[:240]
        _TXR_LREC["init_prime_ms"] = round((_txr_time.perf_counter_ns() - t0) / 1e6, 3)
        dr = _TXR_LREC["domain_rank"]
        if dr is not None:
            _txr_save(f"rank{dr:05d}.json")
        raise
    dt_ms = (_txr_time.perf_counter_ns() - t0) / 1e6
    u1, _, _, a1 = _txr_mem()
    _TXR_LREC["init_prime_ms"] = round(dt_ms, 3)
    _TXR_LREC["prime_mem_before_used_mib"] = u0
    _TXR_LREC["prime_mem_after_used_mib"] = u1
    _TXR_LREC["prime_mem_delta_mib"] = (u1 - u0) if (u0 is not None and u1 is not None) else None
    _TXR_LREC["prime_torch_delta_mib"] = (a1 - a0) if (a0 is not None and a1 is not None) else None
    hv = getattr(getattr(self._backend, "_handle", None), "value", None)
    _TXR_LREC["prime_handle_nonzero"] = bool(hv)
    return rv
_txr_lc.LinkCheckSession.init_and_prime = _wrap_lc_prime

_orig_lc_run = _txr_lc.LinkCheckSession._run
def _wrap_lc_run(self, window, step, layers, *args, **kwargs):
    rv = _orig_lc_run(self, window, step, layers, *args, **kwargs)
    _TXR_LREC["batch_calls"].append({
        "step": step, "tier": kwargs.get("tier"), "cmd_id": kwargs.get("cmd_id"),
        "seg": _txr_Path(kwargs["segment_dir"]).name if kwargs.get("segment_dir") is not None else None,
        "layers": [{"layer_id": s.layer_id, "name": s.name, "rounds": s.rounds, "flags": s.flags, "group_size": s.group_size} for s in layers],
        "res": dict(rv) if isinstance(rv, dict) else rv,
    })
    return rv
_txr_lc.LinkCheckSession._run = _wrap_lc_run

_orig_lc_bg = _txr_lc.LinkCheckSession._bg_analyze
def _wrap_lc_bg(self, *args, **kwargs):
    summary = _orig_lc_bg(self, *args, **kwargs)
    _TXR_LREC["summaries"].append(summary)
    seg_dir = kwargs.get("segment_dir", args[5] if len(args) > 5 else None)
    if seg_dir is not None and self._write_summary:
        p = _txr_Path(seg_dir) / f"host_{self._host_index:05d}.link_summary.json"
        if p.is_file():
            _TXR_LREC["seen_link_summary_files"].setdefault(_txr_Path(seg_dir).name, []).append(p.name)
    return summary
_txr_lc.LinkCheckSession._bg_analyze = _wrap_lc_bg

_orig_lc_close = _txr_lc.LinkCheckSession.close
def _wrap_lc_close(self, *args, **kwargs):
    u0, _, _, _ = _txr_mem()
    t0 = _txr_time.perf_counter_ns()
    try:
        rv = _orig_lc_close(self, *args, **kwargs)
        _TXR_LREC["destroy_ok"] = True
        return rv
    except Exception as exc:
        _TXR_LREC["destroy_ok"] = False
        _TXR_LREC["destroy_err"] = repr(exc)[:200]
        raise
    finally:
        _TXR_LREC["destroy_ms"] = round((_txr_time.perf_counter_ns() - t0) / 1e6, 3)
        u1, _, _, _ = _txr_mem()
        _TXR_LREC["destroy_mem_freed_mib"] = (u0 - u1) if (u0 is not None and u1 is not None) else None
        dr = _TXR_LREC["domain_rank"]
        if dr is not None:
            _txr_save(f"rank{dr:05d}.json")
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


def _sp_groups_from_rt():
    rt = json.loads(Path("/user/config/jobstart_hccl.json").read_bytes())
    by_node = {}
    for d in rt.get("rank_list", []):
        rid = int(str(d["rank_id"]))
        node_idx = rid // 8
        if node_idx in by_node:
            continue
        sp = ""
        for lv in d.get("level_list", []):
            if lv.get("net_layer") == 1:
                sp = str(lv.get("net_instance_id", ""))
                break
        by_node[node_idx] = sp
    sp_map = {}
    for ni, sp in sorted(by_node.items()):
        sp_map.setdefault(sp, []).append(ni)
    return sp_map


def _worker_idle(worker_ips):
    my_ip = _local_eth0_ip()
    code = (
        "import json, os, subprocess\n"
        "smi=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10).stdout\n"
        "idle=sum(1 for l in smi.splitlines() if 'No running processes found in NPU' in l)\n"
        "me=os.getpid(); left=[]\n"
        "for pid in os.listdir('/proc'):\n"
        "  if not pid.isdigit() or int(pid)==me: continue\n"
        "  try: c=open(f'/proc/{pid}/cmdline','rb').read().replace(b'\\x00',b' ').decode('utf-8','replace')\n"
        "  except OSError: continue\n"
        "  if any(k in c for k in ('pretrain_omni','torchrun','launch_omni_')): left.append(int(pid))\n"
        "print('BC'); print(json.dumps({'host':os.uname().nodename.split('.')[0],'idle':idle,'leftover':left})); print('EC')\n"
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
        "import json, subprocess, sys\n"
        f"r=subprocess.run([{py_bin!r},'-m','pip','install','--no-deps','--force-reinstall',{whl_path!r}],capture_output=True,text=True,timeout=120)\n"
        "if r.returncode!=0: print('BI'); print(json.dumps({'ok':False,'err':(r.stderr or '')[-180:]})); print('EI'); sys.exit(0)\n"
        f"c=subprocess.run([{py_bin!r},'-B','-c','import json,importlib.metadata as md,tilexr_straggler; from tilexr_straggler._libs import probe_lib_path; from pathlib import Path; ld=Path(tilexr_straggler.__file__).parent/\"lib\"; print(json.dumps({{\"ver\":md.version(\"tilexr-straggler\"),\"lc_size\":(ld/\"libtile-comm.so\").stat().st_size,\"ll_size\":(ld/\"libtilexr-link.so\").stat().st_size if (ld/\"libtilexr-link.so\").is_file() else 0,\"plib\":str(probe_lib_path())}}))'],capture_output=True,text=True,timeout=20)\n"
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


def _run_cli(host_ip, py_bin, cli_args, timeout=180):
    py_dir = str(Path(py_bin).parent)
    cmd = f"export PATH={shlex.quote(py_dir)}:$PATH; tilexr-straggler " + " ".join(shlex.quote(str(a)) for a in cli_args)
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
    wanted = {i * 8 + lr for i in idxs for lr in range(8)}
    rl = sorted([d for d in rt.get("rank_list", []) if int(str(d["rank_id"])) in wanted], key=lambda x: int(str(x["rank_id"])))
    out_path.write_text(json.dumps({"version": rt.get("version", "2.0"), "status": rt.get("status", "completed"), "rank_list": [dict(d, rank_id=str(ni)) for ni, d in enumerate(rl)]}), encoding="utf-8")


def _parse_losses(log_dir: Path):
    for name in ("node3.log", "node2.log", "node1.log", "node0.log"):
        lp = log_dir / name
        if not lp.is_file():
            continue
        losses, times = {}, []
        for ln in lp.read_text(encoding="utf-8", errors="replace").splitlines():
            mi = ITER_RE.search(ln)
            if not mi:
                continue
            it = int(mi.group(1))
            ml = re.search(r"lm loss\s*:\s*([0-9.eE+-]+)", ln) or re.search(r"\bloss\s*:\s*([0-9.eE+-]+)", ln)
            if ml:
                losses[it] = ml.group(1)
            mt = re.search(r"elapsed time per iteration \(ms\)\s*:\s*([0-9.eE+-]+)", ln)
            if mt:
                times.append((it, float(mt.group(1))))
        if losses:
            return name, losses, times
    return "", {}, []


def _find_segments(cap_dir: Path):
    sroot = cap_dir / "segments"
    if not sroot.is_dir():
        return []
    out = []
    for ident in sorted(sroot.iterdir()):
        if not ident.is_dir():
            continue
        for sd in sorted(ident.iterdir()):
            if sd.is_dir() and (sd / "segment.json").is_file():
                out.append(sd)
    return out


def _root_scatter_check(cap_dir: Path):
    if not cap_dir.is_dir():
        return {"cap_exists": False, "root_batch0_count": 0, "root_rank_clock_count": 0}
    b0 = sorted(p.name for p in cap_dir.glob("batch0-rank*.json"))
    rc = sorted(str(p.relative_to(cap_dir)) for p in cap_dir.glob("rank*/clock.json"))
    return {"cap_exists": True, "root_batch0_count": len(b0), "root_rank_clock_count": len(rc)}


def _analyze_seg(seg_dir: Path, cli_ip: str, py_bin: str, run_pf=True):
    sj = json.loads((seg_dir / "segment.json").read_text(encoding="utf-8"))
    tars = sorted(seg_dir.glob("host_*.tar"))
    sums = sorted(seg_dir.glob("host_*.node_summary.json"))
    lsums = sorted(seg_dir.glob("host_*.link_summary.json"))
    for _ in range(40):
        if len(sums) >= len(tars):
            break
        time.sleep(0.5)
        sums = sorted(seg_dir.glob("host_*.node_summary.json"))
    lsums = sorted(seg_dir.glob("host_*.link_summary.json"))
    dropped, sampled_out, pause_ms, ustar_bad = 0, 0, [], 0
    for tp in tars:
        with tarfile.open(tp, "r:") as tf:
            for m in tf.getmembers():
                if not m.isfile():
                    continue
                if (m.uid, m.gid, m.uname, m.gname) != (0, 0, "", ""):
                    ustar_bad += 1
                raw = tf.extractfile(m).read()
                if m.name.endswith(".bin") and len(raw) >= 64 and raw[-17] == 0x84:
                    dr, so = struct.unpack_from("<QQ", raw, len(raw) - 16)
                    dropped += dr
                    sampled_out += so
                elif m.name.endswith("clock.json"):
                    cj = json.loads(raw.decode("utf-8"))
                    ls = cj.get("last_segment")
                    if isinstance(ls, dict) and ls.get("pause_ms") is not None:
                        pause_ms.append(float(ls["pause_ms"]))
    lsum_schemas, lsum_codes, lsum_tiers, lsum_cmds = set(), set(), set(), set()
    for lp in lsums:
        lo = json.loads(lp.read_text(encoding="utf-8"))
        lsum_schemas.add(lo.get("schema"))
        lsum_codes.add(lo.get("status_code"))
        lsum_tiers.add(lo.get("tier"))
        if lo.get("cmd_id") is not None:
            lsum_cmds.add(lo.get("cmd_id"))
    rc_an, out_an, _ = _run_cli(cli_ip, py_bin, ["analyze-hccl", "--minimum-ns", "1000000", "--marker-noise-ns", "10000", str(seg_dir)], timeout=180)
    m = re.search(r'"status"\s*:\s*"([^"]+)"', out_an)
    pf = None
    if run_pf:
        pf_p = seg_dir.parent / f"{seg_dir.name}.perfetto.json"
        rc_pf, _, _ = _run_cli(cli_ip, py_bin, ["export-perfetto", str(seg_dir), "--output", str(pf_p)], timeout=180)
        valid, sz, ev = False, 0, 0
        if rc_pf == 0 and pf_p.is_file():
            sz = pf_p.stat().st_size
            obj = json.loads(pf_p.read_text(encoding="utf-8"))
            valid = isinstance(obj, dict) and "traceEvents" in obj
            ev = len(obj.get("traceEvents", [])) if valid else 0
        pf = {"rc": rc_pf, "valid": valid, "size": sz, "events": ev}
    return {
        "seg": seg_dir.name, "steps": sj.get("steps"), "cmd_id": sj.get("cmd_id"),
        "n_tars": len(tars), "n_sums": len(sums), "ustar_bad": ustar_bad,
        "n_lsums": len(lsums), "lsum_schemas": sorted(str(x) for x in lsum_schemas),
        "lsum_codes": sorted(lsum_codes), "lsum_tiers": sorted(str(x) for x in lsum_tiers),
        "lsum_cmds": sorted(str(x) for x in lsum_cmds),
        "dropped": dropped, "sampled_out": sampled_out,
        "pause_ms": {"n": len(pause_ms), "min": round(min(pause_ms), 3), "med": round(statistics.median(pause_ms), 3), "max": round(max(pause_ms), 3)} if pause_ms else None,
        "analyze_rc": rc_an, "analyze_status": m.group(1) if m else "",
        "perfetto": pf,
    }


def _pct(vals, q):
    s = sorted(vals)
    return s[int((len(s) - 1) * q)] if s else 0.0


def _stats_ms(ns_vals):
    if not ns_vals:
        return None
    ms = [v / 1e6 for v in ns_vals]
    return {"min": round(min(ms), 3), "med": round(statistics.median(ms), 3), "max": round(max(ms), 3)}


def _run_pangu(cfg, tag, mode, iters, trig_fn, port, base_dir: Path, rt_path: Path, worker_ips, plib, pf_mode="first"):
    psrc = cfg["pangu_source"]
    run_dir = base_dir / tag
    log_dir = run_dir / "logs"
    cap_dir = run_dir / "capture"
    meta_dir = run_dir / "meta"
    if run_dir.exists():
        shutil.rmtree(run_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    meta_dir.mkdir(parents=True, exist_ok=True)
    extra_args = list(cfg["pangu_args"]) + [
        "--train-iters", str(iters), "--seed", "42", "--log-interval", "1",
        "--enable-tilexr", "--tilexr-capture-dir", str(cap_dir), "--tilexr-probe-step-every", "1",
    ]
    ascend_keys = ("LD_LIBRARY_PATH", "ASCEND_HOME_PATH", "ASCEND_TOOLKIT_HOME", "ASCEND_OPP_PATH", "ASCEND_CUSTOM_OPP_PATH", "ATB_HOME_PATH", "ASCEND_AICPU_PATH", "TOOLCHAIN_HOME", "PATH")
    ascend_exports = [f"export {k}={shlex.quote(os.environ[k])}" for k in ascend_keys if os.environ.get(k)]
    base_py = os.environ.get("PYTHONPATH", "")
    full_py = f"{psrc}:{base_py}" if base_py else psrc
    abort_evt = threading.Event()
    stop_watch = threading.Event()
    trig_events = []
    t0_ref = time.monotonic()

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
        LINK_WRAPPER_TMPL,
        "sys.argv=['PanGu.entrypoints.pretrain_omni']+sys.argv[1:]",
        "runpy.run_module('PanGu.entrypoints.pretrain_omni',run_name='__main__')",
    ])

    my_ip = _local_eth0_ip()

    def launch(it):
        nr, ip = it
        lf = log_dir / f"node{nr}.log"
        lt = cfg["local_tmp_root"]
        plog = f"{lt}/plog/{base_dir.name}_{tag}/n{nr}"
        pyc = f"{lt}/pycache/{base_dir.name}_{tag}/n{nr}"
        lpy = f"{lt}/launch_omni_{base_dir.name}_{tag}_n{nr}.py"
        lines = [
            "set -uo pipefail",
            f"mkdir -p {plog!r} {pyc!r} {str(log_dir)!r} {str(meta_dir)!r}",
            "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || true",
            *ascend_exports, f"cd {psrc!r}",
            *[f"unset {k} || true" for k in ENV_UNSET],
            f"export PYTHONPATH={full_py!r}:\"${{PYTHONPATH:-}}\"",
            f"export PYTHONPYCACHEPREFIX={pyc!r}",
            f"export ASCEND_PROCESS_LOG_PATH={plog!r}",
            f"export RANK_TABLE_FILE={str(rt_path)!r}",
            "export HCCL_DETERMINISTIC=true", "export TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1",
            "export HCCL_WHITELIST_DISABLE=1", "export GLOO_SOCKET_IFNAME=eth0",
            "export HCCL_SOCKET_IFNAME=eth0", "export CUDA_DEVICE_MAX_CONNECTIONS=1",
            f"cat <<'EOF_TXR_L' > {lpy!r}",
            lpy_body,
            "EOF_TXR_L",
            f"export LD_PRELOAD={plib!r}",
            f"export TXR_L_MODE={shlex.quote(mode)}",
            f"export TXR_L_META_DIR={shlex.quote(str(meta_dir))}",
            "export PYTHONUNBUFFERED=1",
            "env | grep -E '^(LD_PRELOAD|TILEXR_|IBV_|RDMAV_)' | sort > " + shlex.quote(str(log_dir / f"env{nr}.txt")) + " || true",
            f"torchrun --nnodes={len(worker_ips)} --nproc_per_node=8 --node_rank={nr} --master_addr={worker_ips[0]} --master_port={port} {shlex.quote(lpy)} " + " ".join(shlex.quote(str(x)) for x in extra_args) + f" >{shlex.quote(str(lf))} 2>&1",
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
                break
            time.sleep(0.5)
        if rc == 0:
            rc = p.returncode
        if rc != 0:
            abort_evt.set()
        return str(nr), rc

    wt = None
    if trig_fn:
        wt = threading.Thread(target=trig_fn, args=(cap_dir, stop_watch, t0_ref, trig_events), daemon=True)
        wt.start()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        node_rcs = dict(ex.map(launch, list(enumerate(worker_ips))))
    stop_watch.set()
    if wt:
        wt.join(timeout=5)
    wall_s = round(time.monotonic() - t0_ref, 2)
    all_ok = all(v == 0 for v in node_rcs.values())
    loss_node, losses, times = _parse_losses(log_dir)
    segs = []
    if all_ok:
        time.sleep(2.0)
        sdirs = _find_segments(cap_dir)
        for i, sd in enumerate(sdirs):
            segs.append(_analyze_seg(sd, worker_ips[0], cfg["python_bin"], run_pf=(pf_mode == "all" or (pf_mode == "first" and i == 0))))
    scatter = _root_scatter_check(cap_dir)
    n_err = []
    if not all_ok:
        for _fn in ("node0.log", "node1.log", "node2.log", "node3.log"):
            _fp = log_dir / _fn
            if not _fp.is_file():
                continue
            _hits = [l.strip()[:180] for l in _fp.read_text(encoding="utf-8", errors="replace").splitlines() if any(k in l for k in ("Traceback", "ValueError:", "RuntimeError:", "OSError:", "Error:", "error:"))][-4:]
            if _hits:
                n_err.append(f"[{_fn}] " + " | ".join(_hits))
    steady_ms = [ms for it, ms in times if it >= 4]
    return {
        "tag": tag, "mode": mode, "all_ok": all_ok, "wall_s": wall_s, "node_rcs": node_rcs, "port": port,
        "env0": (log_dir / "env0.txt").read_text().splitlines() if (log_dir / "env0.txt").is_file() else [],
        "trig_events": trig_events, "exit_trig_present": (cap_dir / ".trigger").is_file(),
        "root_scatter": scatter, "cap_dir": str(cap_dir), "meta_dir": str(meta_dir),
        "loss_node": loss_node, "loss_count": len(losses), "losses": losses,
        "iter_ms_med_ge4": round(statistics.median(steady_ms), 2) if steady_ms else None,
        "segs": segs, "err_tail": n_err,
    }


def _summarize_link_meta(meta_dir: Path, run_analyze=False, host_ip="", py_bin="python3"):
    rank_files = sorted(meta_dir.glob("rank*.json"))
    if not rank_files:
        return {"n_ranks": 0}
    recs = [json.loads(p.read_text(encoding="utf-8")) for p in rank_files]
    r0 = next((r for r in recs if r.get("domain_rank") == 0), recs[0])
    prime_ms = [r["init_prime_ms"] for r in recs if r.get("init_prime_ms") is not None]
    delta_mib = [r["prime_mem_delta_mib"] for r in recs if r.get("prime_mem_delta_mib") is not None]
    tdelta_mib = [r["prime_torch_delta_mib"] for r in recs if r.get("prime_torch_delta_mib") is not None]
    entry_used = [r["entry_mem_used_mib"] for r in recs if r.get("entry_mem_used_mib") is not None]
    freed_mib = [r["destroy_mem_freed_mib"] for r in recs if r.get("destroy_mem_freed_mib") is not None]
    dest_ms = [r["destroy_ms"] for r in recs if r.get("destroy_ms") is not None]

    # Aggregate batch calls by (step, tier, cmd_id)
    by_call = {}
    for r in recs:
        for c in r.get("batch_calls", []):
            k = (c.get("step"), c.get("tier"), c.get("cmd_id"))
            by_call.setdefault(k, []).append(c)
    calls_out = []
    for (step, tier, cmd_id), items in sorted(by_call.items(), key=lambda x: (x[0][0] or 0, str(x[0][1]))):
        res_list = [i.get("res") or {} for i in items]
        codes = sorted({x.get("status_code") for x in res_list})
        exec_ls = sorted({x.get("executed_layers") for x in res_list})
        rec_cnts = sorted({x.get("record_count") for x in res_list})
        bw_ns = [x["batch_wall_ns"] for x in res_list if isinstance(x.get("batch_wall_ns"), (int, float))]
        sample_layers = [{"id": l["layer_id"], "name": l["name"], "rounds": l["rounds"], "flags": l["flags"]} for l in items[0].get("layers", [])]
        calls_out.append({
            "step": step, "tier": tier, "cmd_id": cmd_id, "seg": items[0].get("seg"),
            "n_ranks": len(items), "status_codes": codes, "executed_layers": exec_ls,
            "record_counts": rec_cnts, "batch_wall_ms": _stats_ms(bw_ns), "layers": sample_layers,
        })

    # Per-layer OWD/BW & domain_analysis on all 32 ranks for each batch step
    layer_owd, layer_bw, layer_tx = {}, {}, {}
    by_step_summaries = {}
    for r in recs:
        for s in r.get("summaries", []):
            st = (s.get("step"), s.get("tier"), s.get("cmd_id"))
            by_step_summaries.setdefault(st, []).append(s)
            for _, ld in (s.get("layers") or {}).items():
                nm = ld.get("name")
                for owd in (ld.get("peer_owd_ns") or {}).values():
                    layer_owd.setdefault(nm, []).append(float(owd))
                for bw in (ld.get("peer_bw_gbps") or {}).values():
                    layer_bw.setdefault(nm, []).append(float(bw))
                for tx in (ld.get("peer_tx_done_ns") or {}).values():
                    layer_tx.setdefault(nm, []).append(float(tx))

    layer_stats = {}
    for nm in sorted(layer_owd):
        owds = layer_owd[nm]
        bws = layer_bw.get(nm, [])
        txs = layer_tx.get(nm, [])
        layer_stats[nm] = {
            "n": len(owds),
            "owd_us": {"min": round(min(owds) / 1e3, 2), "med": round(statistics.median(owds) / 1e3, 2), "p95": round(_pct(owds, 0.95) / 1e3, 2), "max": round(max(owds) / 1e3, 2)},
            "bw_gbps": {"min": round(min(bws), 2), "med": round(statistics.median(bws), 2), "max": round(max(bws), 2)} if bws else None,
            "tx_done_us_med": round(statistics.median(txs) / 1e3, 2) if txs else None,
        }

    def _analyze_on_host(meta_dir: Path, p_dict: dict, by_step_summaries: dict):
        code = (
            "import json, sys\n"
            "from tilexr_straggler.link_analysis import analyze_domain_batch\n"
            "from tilexr_straggler.link_topology import LinkDomainPlan\n"
            "p = json.loads(sys.argv[1])\n"
            "meta_dir = sys.argv[2]\n"
            "from pathlib import Path\n"
            "recs = [json.loads(x.read_text(encoding='utf-8')) for x in sorted(Path(meta_dir).glob('rank*.json'))]\n"
            "by_st = {}\n"
            "for r in recs:\n"
            "  for s in r.get('summaries', []):\n"
            "    k = (s.get('step'), s.get('tier'), s.get('cmd_id'))\n"
            "    by_st.setdefault(k, []).append(s)\n"
            "plan = LinkDomainPlan(p['pod'], p['domain_id'], 0, p['domain_size'], tuple(p['domain_global_ranks']), tuple(p['server_of_dr']), tuple(p['chassis_of_dr']), (), ())\n"
            "out = []\n"
            "for (step, tier, cmd_id), reps in sorted(by_st.items(), key=lambda x: (x[0][0] or 0, str(x[0][1]))):\n"
            "  out.append({'step': step, 'tier': tier, 'cmd_id': cmd_id, 'n_ranks': len(reps), 'verdict': analyze_domain_batch(plan, reps)})\n"
            "print('BV'); print(json.dumps(out)); print('EV')\n"
        )
        av = [py_bin, "-B", "-", json.dumps(p_dict), str(meta_dir)]
        if host_ip != _local_eth0_ip():
            av = _ssh_argv(host_ip, f"{shlex.quote(py_bin)} -B - {shlex.quote(json.dumps(p_dict))} {shlex.quote(str(meta_dir))}")
        r = subprocess.run(av, input=code, capture_output=True, text=True, timeout=60)
        so = (r.stdout or "").replace("\r", "")
        if "BV\n" in so and "EV" in so:
            return json.loads(so.split("BV\n", 1)[1].split("EV", 1)[0].strip())
        return [{"err": "analyze_failed", "rc": r.returncode, "tail": (r.stderr or "")[-180:]}]

    verdicts = _analyze_on_host(meta_dir, r0["plan"], by_step_summaries) if (run_analyze and r0.get("plan")) else []

    seen_lsf = {}
    for r in recs:
        for k, v in (r.get("seen_link_summary_files") or {}).items():
            seen_lsf.setdefault(k, set()).update(v)

    return {
        "n_ranks": len(recs),
        "all_instantiated": all(r.get("link_instantiated") for r in recs),
        "all_handle_nonzero": all(r.get("prime_handle_nonzero") for r in recs),
        "destroy_ok_count": sum(1 for r in recs if r.get("destroy_ok") is True),
        "destroy_errs": [r.get("destroy_err") for r in recs if r.get("destroy_err")][:3],
        "init_prime_errs": [r.get("init_prime_err") for r in recs if r.get("init_prime_err")][:3],
        "plan": r0.get("plan"),
        "init_prime_ms": {"min": round(min(prime_ms), 2), "med": round(statistics.median(prime_ms), 2), "max": round(max(prime_ms), 2)} if prime_ms else None,
        "entry_mem_used_mib_med": round(statistics.median(entry_used), 2) if entry_used else None,
        "prime_mem_delta_mib": {"min": round(min(delta_mib), 2), "med": round(statistics.median(delta_mib), 2), "max": round(max(delta_mib), 2)} if delta_mib else None,
        "prime_torch_delta_mib_med": round(statistics.median(tdelta_mib), 2) if tdelta_mib else None,
        "destroy_mem_freed_mib_med": round(statistics.median(freed_mib), 2) if freed_mib else None,
        "destroy_ms_med": round(statistics.median(dest_ms), 2) if dest_ms else None,
        "calls": calls_out,
        "layer_stats": layer_stats,
        "domain_verdicts": verdicts,
        "seg_calls_r0": r0.get("seg_calls"),
        "dyn_events_r0": r0.get("dyn_events"),
        "seen_link_summary_files": {k: sorted(v) for k, v in sorted(seen_lsf.items())},
    }


def _cmp_losses(ref_l, cur_l):
    common = sorted(set(ref_l) & set(cur_l))
    mm = [k for k in common if ref_l[k] != cur_l[k]]
    return {"compared": len(common), "mismatch": len(mm), "mm_steps": mm[:5]}


def main():
    rcfg = json.loads(sys.argv[1])
    whl_path = rcfg["whl_path"]
    assert hashlib.sha256(Path(whl_path).read_bytes()).hexdigest() == rcfg["expected_sha"]
    ws = Path(rcfg["ws_root"])
    cfg = json.loads((ws / "runs/pangu32p-big24l-r2/cfg.json").read_text(encoding="utf-8"))
    cfg["local_tmp_root"] = rcfg["local_tmp_root"]
    cfg["python_bin"] = rcfg["python_bin"]
    base_dir = Path(rcfg["run_root"])
    base_dir.mkdir(parents=True, exist_ok=True)

    vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
    my_ip = _local_eth0_ip()
    all_ips = [
        my_ip if i == 0 else subprocess.run(_ssh_argv(vc[i], "ip -4 -o addr show eth0"), capture_output=True, text=True, timeout=15).stdout.split()[3].split("/")[0]
        for i in range(len(vc))
    ]
    sp_map = _sp_groups_from_rt()
    idle_all = _worker_idle(all_ips)
    chosen_sp, idxs = None, None
    for sp, members in sorted(sp_map.items()):
        free_m = [m for m in members if idle_all.get(str(m), {}).get("ok") and idle_all[str(m)].get("idle") == 8 and not idle_all[str(m)].get("leftover")]
        if len(free_m) >= 4:
            chosen_sp, idxs = sp, free_m[:4]
            break
    if not idxs:
        print("BS3"); print(json.dumps({"aborted": "no_idle_single_sp_4nodes", "sp_map": sp_map, "idle_all": idle_all})); print("ES3"); return

    worker_ips = [all_ips[i] for i in idxs]
    w_inst = _install_verify(worker_ips, rcfg["python_bin"], whl_path)
    if not all(v.get("ok") and v.get("ver") == "0.2.11" and v.get("ll_size", 0) > 0 for v in w_inst.values()):
        print("BS3"); print(json.dumps({"aborted": "install_verify_fail", "w_inst": w_inst})); print("ES3"); return
    plib = str(w_inst["0"].get("plib") or "").strip()
    if not plib.endswith("libtilexr_hccl_probe.so"):
        print("BS3"); print(json.dumps({"aborted": "probe_lib_missing", "plib": plib})); print("ES3"); return

    rt_sub = base_dir / "jobstart_hccl_sub.json"
    _slice_rt(idxs, rt_sub)
    iters = int(rcfg.get("train_iters", 17))
    out = {"chosen_sp": chosen_sp[:8], "sp_map": {k[:8]: v for k, v in sp_map.items()}, "worker_indices": idxs, "w_inst": w_inst, "train_iters": iters}

    # Case L0: default link_check_profile=None
    l0 = _run_pangu(cfg, "L0_default", "l0", iters, None, _pick_free_port(31410), base_dir, rt_sub, worker_ips, plib, pf_mode="first")
    l0_losses = l0.pop("losses", {})
    l0_mp = Path(l0["meta_dir"]) / "l0_r0.json"
    l0["wrapper_r0"] = json.loads(l0_mp.read_text(encoding="utf-8")) if l0_mp.is_file() else None
    out["l0"] = l0
    (base_dir / "l0_done.json").write_text(json.dumps(l0, indent=1), encoding="utf-8")
    if not l0["all_ok"]:
        out["post_idle"] = _worker_idle(worker_ips)
        print("BS3"); print(json.dumps(out)); print("ES3"); return

    # Case L1: full7, segment_steps=5, segment_keep=4, 17 steps (3 Tier1 closes + 2-step tail allow_control=False)
    pre1 = _worker_idle(worker_ips)
    if not all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") for v in pre1.values()):
        out["aborted"] = "not_idle_before_l1"; out["pre1"] = pre1
        print("BS3"); print(json.dumps(out)); print("ES3"); return
    l1 = _run_pangu(cfg, "L1_full7", "l1", iters, None, _pick_free_port(31440), base_dir, rt_sub, worker_ips, plib, pf_mode="first")
    l1_losses = l1.pop("losses", {})
    l1["loss_cmp_vs_l0"] = _cmp_losses(l0_losses, l1_losses)
    l1["link_meta"] = _summarize_link_meta(Path(l1["meta_dir"]), run_analyze=True, host_ip=worker_ips[0], py_bin=rcfg["python_bin"])
    out["l1"] = l1
    (base_dir / "l1_done.json").write_text(json.dumps(l1, indent=1), encoding="utf-8")
    if not l1["all_ok"]:
        out["post_idle"] = _worker_idle(worker_ips)
        print("BS3"); print(json.dumps(out)); print("ES3"); return

    # Case L2: core3, segment_steps=5, segment_keep=2, Tier2 CLOS6 rounds=3 before seg 1 closes
    pre2 = _worker_idle(worker_ips)
    if not all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") for v in pre2.values()):
        out["aborted"] = "not_idle_before_l2"; out["pre2"] = pre2
        print("BS3"); print(json.dumps(out)); print("ES3"); return
    trig_l2 = json.dumps({"cmd_id": "t2-clos6", "actions": ["link_check"], "params": {"link_check": {"mode": "steady", "port": "clos6", "rounds": 3}}})

    def watch_l2(cap_dir: Path, stop_w, t0_r, evts):
        tf, tmp = cap_dir / ".trigger", cap_dir / ".trigger.tmp"
        while not stop_w.is_set():
            sr = cap_dir / "segments"
            if sr.is_dir():
                for d in sr.iterdir():
                    if d.is_dir() and (d / "00000000" / "segment.json").is_file():
                        tmp.write_text(trig_l2, encoding="utf-8")
                        os.replace(str(tmp), str(tf))
                        evts.append({"name": "t2-clos6_for_seg1", "wall_s": round(time.monotonic() - t0_r, 3)})
                        return
            stop_w.wait(0.05)

    l2 = _run_pangu(cfg, "L2_core3_t2", "l2", iters, watch_l2, _pick_free_port(31470), base_dir, rt_sub, worker_ips, plib, pf_mode="none")
    l2_losses = l2.pop("losses", {})
    l2["loss_cmp_vs_l0"] = _cmp_losses(l0_losses, l2_losses)
    l2["link_meta"] = _summarize_link_meta(Path(l2["meta_dir"]), run_analyze=False, host_ip=worker_ips[0], py_bin=rcfg["python_bin"])
    # Verify evicted segment dirs (00000000, 00000001) are completely removed
    sr2 = Path(l2["cap_dir"]) / "segments"
    evicted = {}
    if sr2.is_dir():
        idents = [d for d in sr2.iterdir() if d.is_dir()]
        if idents:
            id0 = idents[0]
            evicted = {
                "ident": id0.name,
                "kept_dirs": sorted(p.name for p in id0.iterdir() if p.is_dir()),
                "seg0_exists": (id0 / "00000000").exists(),
                "seg1_exists": (id0 / "00000001").exists(),
                "leftover_lsums_in_evicted": [str(p) for n in ("00000000", "00000001") for p in ((id0 / n).glob("*.link_summary.json") if (id0 / n).is_dir() else [])],
            }
    l2["eviction_check"] = evicted
    out["l2"] = l2

    out["post_idle"] = _worker_idle(worker_ips)
    (base_dir / "v0211_s3_summary.json").write_text(json.dumps(out, indent=1), encoding="utf-8")

    # Compact stdout strictly < 28 KB
    out["summary_path"] = str(base_dir / "v0211_s3_summary.json")
    if len(json.dumps(out)) > 24000:
        for k in ("l0", "l1", "l2"):
            if k in out and "env0" in out[k]:
                out[k]["env0"] = out[k]["env0"][:4]
            if k in out and "link_meta" in out[k] and out[k]["link_meta"].get("plan"):
                for pk in ("domain_global_ranks", "server_of_dr", "chassis_of_dr"):
                    out[k]["link_meta"]["plan"].pop(pk, None)
    if len(json.dumps(out)) > 25000:
        if "l2" in out and "link_meta" in out["l2"] and out["l2"]["link_meta"].get("plan"):
            out["l2"]["link_meta"]["plan"].pop("all_prime_layers", None)
        if "l1" in out and "link_meta" in out["l1"]:
            out["l1"]["link_meta"].pop("seg_calls_r0", None)
        if "l2" in out and "link_meta" in out["l2"]:
            out["l2"]["link_meta"].pop("seg_calls_r0", None)
    print("BS3"); print(json.dumps(out)); print("ES3")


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
        input=REMOTE_S3.encode("utf-8"), capture_output=True, timeout=840, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BS3\n" in so and "ES3" in so:
        sys.stdout.write(so.split("BS3\n", 1)[1].split("ES3", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
