#!/usr/bin/env python3
"""P1: 128P (worker-0..15, 2+14 = 16P+112P) cross-dual-SP PanGu smoke for tilexr_straggler v0.2.12 (fd348e0a).

- Requires ALL 16/16 nodes idle (8/8 cards, leftover=[]); otherwise cleanly aborts and skips P1.
- Zero manual low-level env (LD_PRELOAD only); default zero-arg PanGu path (link_check_profile='core3').
- Verifies 128/128 smooth downgrade (0/128 libtilexr-link.so), L0=112P & L0=16P MTE clock sync,
  L1 rdma_ndr (hrn5_0), 16-host host_tar pause_ms, analyze-hccl 4/4 complete, seg 0 Perfetto valid.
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

REMOTE_P1 = r'''#!/usr/bin/env python3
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
DOWNGRADE_WARN = "\u5e38\u9a7b\u6162\u94fe\u8def\u63a2\u6d4b\u8df3\u8fc7\uff1a\u5f53\u524d\u62d3\u6251\u5b58\u5728\u975e {8, 16, 32, 64, 128} \u89c4\u6a21\u5e38\u9a7b\u57df\uff0c\u5df2\u5e73\u6ed1\u9000\u56de\u7eaf\u88ab\u52a8\u91c7\u96c6"

OBSERVER_WRAPPER = r"""
import inspect as _txr_inspect, json as _txr_json, os as _txr_os
from pathlib import Path as _txr_Path
import tilexr_straggler as _txr_pkg
import tilexr_straggler.training as _txr_tr
import tilexr_straggler.segments as _txr_sg
import tilexr_straggler.link_check as _txr_lc

_TXR_META_DIR = _txr_Path(_txr_os.environ["TXR_P1_META_DIR"])
_TXR_MIB = float(1024 * 1024)
_TXR_REC = {
    "rank": None,
    "ts_default_profile": _txr_inspect.signature(_txr_tr.training_session).parameters["link_check_profile"].default,
    "link_so_loaded_at_entry": False,
    "link_so_loaded_at_shutdown": False,
    "link_instantiated": False,
    "init_prime_count": 0,
    "destroy_count": 0,
    "bk_prime_count": 0,
    "entry_mem_used_mib": None,
    "shutdown_mem_used_mib": None,
    "seg_count": 0,
}

def _txr_mem():
    try:
        import torch
        free_b, total_b = torch.npu.mem_get_info()
        return round((total_b - free_b) / _TXR_MIB, 2)
    except Exception:
        return None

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
    kwargs["segment_steps"] = 5
    kwargs["segment_keep"] = 4
    kwargs.pop("link_check_profile", None)
    return _orig_ts(*args, **kwargs)
_txr_tr.training_session = _wrap_ts
_txr_pkg.training_session = _wrap_ts

_orig_sg_init = _txr_sg.Segments.__init__
def _wrap_sg_init(self, *args, **kwargs):
    _orig_sg_init(self, *args, **kwargs)
    _TXR_REC["rank"] = int(self.window.rank)
    _TXR_REC["link_so_loaded_at_entry"] = _txr_has_link_so()
    _TXR_REC["entry_mem_used_mib"] = _txr_mem()
_txr_sg.Segments.__init__ = _wrap_sg_init

_orig_sg_close = _txr_sg.Segments.close
def _wrap_sg_close(self, *args, **kwargs):
    rv = _orig_sg_close(self, *args, **kwargs)
    _TXR_REC["seg_count"] += 1
    return rv
_txr_sg.Segments.close = _wrap_sg_close

_orig_sg_shutdown = _txr_sg.Segments.shutdown
def _wrap_sg_shutdown(self, *args, **kwargs):
    rv = _orig_sg_shutdown(self, *args, **kwargs)
    _TXR_REC["link_so_loaded_at_shutdown"] = _txr_has_link_so()
    _TXR_REC["shutdown_mem_used_mib"] = _txr_mem()
    _txr_save()
    return rv
_txr_sg.Segments.shutdown = _wrap_sg_shutdown

_orig_lc_init = _txr_lc.LinkCheckSession.__init__
def _wrap_lc_init(self, *args, **kwargs):
    _TXR_REC["link_instantiated"] = True
    return _orig_lc_init(self, *args, **kwargs)
_txr_lc.LinkCheckSession.__init__ = _wrap_lc_init

_orig_lc_prime = _txr_lc.LinkCheckSession.init_and_prime
def _wrap_lc_prime(self, *args, **kwargs):
    _TXR_REC["init_prime_count"] += 1
    return _orig_lc_prime(self, *args, **kwargs)
_txr_lc.LinkCheckSession.init_and_prime = _wrap_lc_prime

_orig_lc_close = _txr_lc.LinkCheckSession.close
def _wrap_lc_close(self, *args, **kwargs):
    _TXR_REC["destroy_count"] += 1
    return _orig_lc_close(self, *args, **kwargs)
_txr_lc.LinkCheckSession.close = _wrap_lc_close

_orig_bk_prime = _txr_lc.CtypesLinkBackend.init_and_prime
def _wrap_bk_prime(self, *args, **kwargs):
    _TXR_REC["bk_prime_count"] += 1
    return _orig_bk_prime(self, *args, **kwargs)
_txr_lc.CtypesLinkBackend.init_and_prime = _wrap_bk_prime
"""


def _run(argv, timeout=300):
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


def _topo_16():
    rt = json.loads(Path("/user/config/jobstart_hccl.json").read_bytes())
    by_node = {}
    rank_to_sp = {}
    net_layers = set()
    for d in rt.get("rank_list", []):
        rk = int(str(d["rank_id"]))
        ni = rk // 8
        lvs = d.get("level_list") or []
        for lv in lvs:
            if lv.get("net_layer") is not None:
                net_layers.add(int(lv["net_layer"]))
        l1 = next((str(lv.get("net_instance_id", "")) for lv in lvs if int(lv.get("net_layer", -1)) == 1), "")
        rank_to_sp[rk] = l1[:8]
        if ni not in by_node:
            by_node[ni] = l1
    groups = {}
    for k, v in sorted(by_node.items()):
        groups.setdefault(v[:16], []).append(k)
    return {
        "l1_groups": {k: vs for k, vs in sorted(groups.items())},
        "sp_sizes_ranks": {k[:8]: len(vs) * 8 for k, vs in sorted(groups.items())},
        "is_2plus14": sorted(len(vs) for vs in groups.values()) == [2, 14],
        "net_layers": sorted(net_layers),
        "n_ranks_rt": len(rt.get("rank_list", [])),
    }, rank_to_sp


def _probe_hosts(vc_hosts):
    my_ip = _local_eth0_ip()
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
        av = ["python3", "-B", "-"] if (idx == 0 or h == my_ip or h.split(".")[0] == my_host) else _ssh_argv(h, "python3 -B -")
        try:
            r = subprocess.run(av, input=code, capture_output=True, text=True, timeout=25)
            so = (r.stdout or "").replace("\r", "")
            if "BP\n" in so and "EP" in so:
                return str(idx), {"ok": True, **json.loads(so.split("BP\n", 1)[1].split("EP", 1)[0].strip())}
        except Exception as exc:
            return str(idx), {"ok": False, "err": str(exc)[:100]}
        return str(idx), {"ok": False, "rc": r.returncode}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(vc_hosts)) as ex:
        return dict(ex.map(one, enumerate(vc_hosts)))


def _install_verify(worker_ips, py_bin, whl_path: str):
    my_ip = _local_eth0_ip()
    code = (
        "import hashlib, json, subprocess, sys\n"
        f"r=subprocess.run([{py_bin!r},'-m','pip','install','--no-deps','--force-reinstall',{whl_path!r}],capture_output=True,text=True,timeout=120)\n"
        "if r.returncode!=0: print('BI'); print(json.dumps({'ok':False,'err':(r.stderr or '')[-160:]})); print('EI'); sys.exit(0)\n"
        f"c=subprocess.run([{py_bin!r},'-B','-c','import hashlib,json,importlib.metadata as md,tilexr_straggler; from tilexr_straggler._libs import probe_lib_path; from pathlib import Path; ld=Path(tilexr_straggler.__file__).parent/\"lib\"; lc=ld/\"libtile-comm.so\"; ll=ld/\"libtilexr-link.so\"; po=ld/\"tilexr/kernels/tilexr_alltoall_a5_probe_kernel.o\"; print(json.dumps({{\"ver\":md.version(\"tilexr-straggler\"),\"lc_sha12\":hashlib.sha256(lc.read_bytes()).hexdigest()[:12],\"ll_size\":ll.stat().st_size,\"ll_sha12\":hashlib.sha256(ll.read_bytes()).hexdigest()[:12],\"po_sha12\":hashlib.sha256(po.read_bytes()).hexdigest()[:12],\"plib\":str(probe_lib_path())}}))'],capture_output=True,text=True,timeout=20)\n"
        "d=json.loads(c.stdout.strip().splitlines()[-1]) if c.returncode==0 else {'err':c.stderr[-120:]}\n"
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


def _run_cli(host_ip, py_bin, cli_args, timeout=300):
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


def _arg_int(args, flag, default):
    for i, a in enumerate(args):
        if a == flag and i + 1 < len(args):
            return int(args[i + 1])
    return default


def _set_gbs(base_args, new_gbs):
    out = list(base_args)
    for i, a in enumerate(out):
        if a == "--global-batch-size" and i + 1 < len(out):
            out[i + 1] = str(new_gbs)
            return out
    return out + ["--global-batch-size", str(new_gbs)]


def _mm(vals, nd=3):
    if not vals:
        return None
    return {"n": len(vals), "min": round(min(vals), nd), "med": round(statistics.median(vals), nd), "max": round(max(vals), nd)}


def _parse_losses(log_dir: Path, n_nodes: int):
    for nr in range(n_nodes - 1, -1, -1):
        lp = log_dir / f"node{nr}.log"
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
            return f"node{nr}.log", losses, times
    return "", {}, []


def _scan_logs(log_dir: Path, n_nodes: int):
    warn_nodes, auto_nodes, sel_nodes = [], [], []
    rdma_samples, link_hits, fb_hits = [], [], []
    for nr in range(n_nodes):
        lp = log_dir / f"node{nr}.log"
        if not lp.is_file():
            continue
        txt = lp.read_text(encoding="utf-8", errors="replace")
        if DOWNGRADE_WARN in txt:
            warn_nodes.append(nr)
        ha = hs = False
        for ln in txt.splitlines():
            s = ln.strip()
            if "Auto-discovered RDMA NIC" in s and "hrn5_0" in s:
                ha = True
                if len(rdma_samples) < 4:
                    rdma_samples.append(f"[n{nr}] {s[:180]}")
            if "RDMA selected" in s and "hrn5_0" in s and "standard verbs Host submission" in s:
                hs = True
                if len(rdma_samples) < 6:
                    rdma_samples.append(f"[n{nr}] {s[:180]}")
            if any(k in s for k in ("TxrLinkInitAndPrime", "TxrLinkDestroy", "libtilexr-link.so")) and len(link_hits) < 6:
                link_hits.append(f"[n{nr}] {s[:180]}")
            if "fallback" in s.lower() and "rdma" in s.lower() and len(fb_hits) < 6:
                fb_hits.append(f"[n{nr}] {s[:180]}")
        if ha:
            auto_nodes.append(nr)
        if hs:
            sel_nodes.append(nr)
    return {
        "downgrade_warn_nodes": warn_nodes, "rdma_auto_hrn5_0_nodes": auto_nodes,
        "rdma_selected_std_verbs_nodes": sel_nodes, "rdma_samples": rdma_samples,
        "link_log_hits": link_hits, "rdma_fallback_hits": fb_hits,
    }


def _root_scatter_check(cap_dir: Path):
    if not cap_dir.is_dir():
        return {"cap_exists": False, "root_batch0_count": 0, "root_rank_clock_count": 0}
    return {
        "cap_exists": True,
        "root_batch0_count": len(list(cap_dir.glob("batch0-rank*.json"))),
        "root_rank_clock_count": len(list(cap_dir.glob("rank*/clock.json"))),
    }


def _analyze_seg(seg_dir: Path, cli_ip: str, py_bin: str, world_size: int, rank_to_sp: dict, run_pf: bool):
    sj = json.loads((seg_dir / "segment.json").read_text(encoding="utf-8"))
    tars = sorted(seg_dir.glob("host_*.tar"))
    sums = sorted(seg_dir.glob("host_*.node_summary.json"))
    for _ in range(50):
        if len(sums) >= len(tars) and len(tars) > 0:
            break
        time.sleep(0.5)
        sums = sorted(seg_dir.glob("host_*.node_summary.json"))
    lsums = sorted(seg_dir.glob("host_*.link_summary.json"))
    loose_ranks = len([p for p in seg_dir.iterdir() if p.name.startswith("rank")])

    dropped = sampled_out = ustar_bad = bin_bytes = clk_bytes = 0
    magics, shifts, cal_lens, gens = set(), set(), set(), set()
    pause_ms = []
    present_ranks = set()
    l0_backends, l1_backends, l1_transports = set(), set(), set()
    err_by_sp = {}
    dom_acc = {}

    for tp in tars:
        with tarfile.open(tp, "r:") as tf:
            for m in tf.getmembers():
                if not m.isfile():
                    continue
                if (m.uid, m.gid, m.uname, m.gname) != (0, 0, "", ""):
                    ustar_bad += 1
                raw = tf.extractfile(m).read()
                if m.name.endswith(".bin"):
                    bin_bytes += len(raw)
                    mr = re.search(r"rank(\d+)/", m.name)
                    if mr:
                        present_ranks.add(int(mr.group(1)))
                    if len(raw) >= 64:
                        magics.add(raw[:7].decode("ascii", "replace"))
                        shifts.add(int(struct.unpack_from("<Q", raw, 56)[0]))
                    if len(raw) >= 64 and raw[-17] == 0x84:
                        dr, so = struct.unpack_from("<QQ", raw, len(raw) - 16)
                        dropped += dr
                        sampled_out += so
                elif m.name.endswith("clock.json"):
                    clk_bytes += len(raw)
                    cj = json.loads(raw.decode("utf-8"))
                    rk = cj.get("rank")
                    if rk is None:
                        mr = re.search(r"rank(\d+)/clock\.json", m.name)
                        rk = int(mr.group(1)) if mr else -1
                    sp = rank_to_sp.get(int(rk), "unk")
                    en = cj.get("error_ns")
                    if isinstance(en, (int, float)):
                        err_by_sp.setdefault(sp, []).append(float(en))
                    gens.add(cj.get("generation"))
                    cal_lens.add(len(cj.get("calibrations") or []))
                    ls = cj.get("last_segment")
                    if isinstance(ls, dict) and ls.get("pause_ms") is not None:
                        pause_ms.append(float(ls["pause_ms"]))
                    for dm in cj.get("domains") or []:
                        lv = dm.get("level")
                        bk = str(dm.get("backend"))
                        tr = str(dm.get("transport"))
                        mc = len(dm.get("members") or [])
                        if lv == 0:
                            l0_backends.add(bk)
                        elif lv == 1:
                            l1_backends.add(bk)
                            l1_transports.add(tr)
                        dk = f"L{lv}_ldr{dm.get('leader')}_m{mc}_bk{bk}"
                        acc = dom_acc.setdefault(dk, {
                            "level": lv, "member_count": mc, "sp": sp if lv == 0 else "cross",
                            "backend": bk, "transports": set(), "error_cycles": [],
                            "create_ms": [], "measure_ms": [], "destroy_ms": [],
                        })
                        acc["transports"].add(tr)
                        if isinstance(dm.get("error_cycles"), (int, float)):
                            acc["error_cycles"].append(float(dm["error_cycles"]))
                        for sk, tk in (("create_ns", "create_ms"), ("measure_ns", "measure_ms"), ("destroy_ns", "destroy_ms")):
                            if isinstance(dm.get(sk), (int, float)):
                                acc[tk].append(float(dm[sk]) / 1e6)

    dom_sum = {
        dk: {
            "level": a["level"], "member_count": a["member_count"], "sp": a["sp"],
            "backend": a["backend"], "transports": sorted(a["transports"]),
            "error_cycles": _mm(a["error_cycles"], 1),
            "create_ms": _mm(a["create_ms"], 3),
            "measure_ms": _mm(a["measure_ms"], 3),
            "destroy_ms": _mm(a["destroy_ms"], 3),
        }
        for dk, a in sorted(dom_acc.items())
    }

    rc_an, out_an, _ = _run_cli(cli_ip, py_bin, ["analyze-hccl", "--minimum-ns", "1000000", "--marker-noise-ns", "10000", str(seg_dir)], timeout=300)
    m = re.search(r'"status"\s*:\s*"([^"]+)"', out_an)
    pf = None
    if run_pf:
        pf_p = seg_dir.parent / f"{seg_dir.name}.perfetto.json"
        rc_pf, _, _ = _run_cli(cli_ip, py_bin, ["export-perfetto", str(seg_dir), "--output", str(pf_p)], timeout=300)
        valid, sz, ev = False, 0, 0
        if rc_pf == 0 and pf_p.is_file():
            sz = pf_p.stat().st_size
            obj = json.loads(pf_p.read_text(encoding="utf-8"))
            valid = isinstance(obj, dict) and "traceEvents" in obj
            ev = len(obj.get("traceEvents", [])) if valid else 0
        pf = {"rc": rc_pf, "valid": valid, "size": sz, "events": ev}

    return {
        "seg": seg_dir.name, "layout": sj.get("layout"), "steps": sj.get("steps"),
        "loose_ranks": loose_ranks, "n_tars": len(tars), "n_sums": len(sums), "n_lsums": len(lsums),
        "n_ranks": len(present_ranks), "ustar_bad": ustar_bad,
        "magics": sorted(magics), "shifts": sorted(shifts),
        "bin_bytes": bin_bytes, "clk_bytes": clk_bytes,
        "dropped": dropped, "sampled_out": sampled_out,
        "cal_lens": sorted(cal_lens), "gens_uniform": len(gens) == 1,
        "pause_ms": _mm(pause_ms, 3),
        "l0_backends": sorted(l0_backends), "l1_backends": sorted(l1_backends), "l1_transports": sorted(l1_transports),
        "error_ns_by_sp": {k: _mm(v, 1) for k, v in sorted(err_by_sp.items())},
        "domains_summary": dom_sum,
        "analyze_rc": rc_an, "analyze_status": m.group(1) if m else "",
        "perfetto": pf,
    }


def _summarize_observer(meta_dir: Path, world_size: int):
    files = sorted(meta_dir.glob("rank*.json"))
    if not files:
        return {"n_files": 0}
    recs = [json.loads(p.read_text(encoding="utf-8")) for p in files]
    return {
        "n_files": len(recs), "expected": world_size,
        "ts_default_profiles": sorted({str(r.get("ts_default_profile")) for r in recs}),
        "link_so_loaded_at_entry_count": sum(1 for r in recs if r.get("link_so_loaded_at_entry")),
        "link_so_loaded_at_shutdown_count": sum(1 for r in recs if r.get("link_so_loaded_at_shutdown")),
        "link_instantiated_count": sum(1 for r in recs if r.get("link_instantiated")),
        "init_prime_total": sum(int(r.get("init_prime_count") or 0) for r in recs),
        "destroy_total": sum(int(r.get("destroy_count") or 0) for r in recs),
        "bk_prime_total": sum(int(r.get("bk_prime_count") or 0) for r in recs),
        "seg_counts": sorted({int(r.get("seg_count") or 0) for r in recs}),
        "entry_mem_used_mib": _mm([float(r["entry_mem_used_mib"]) for r in recs if isinstance(r.get("entry_mem_used_mib"), (int, float))], 2),
        "shutdown_mem_used_mib": _mm([float(r["shutdown_mem_used_mib"]) for r in recs if isinstance(r.get("shutdown_mem_used_mib"), (int, float))], 2),
    }


def _launch_128p(cfg, tag, p_args, iters, base_dir: Path, worker_ips, my_ip, py_bin, plib):
    run_dir = base_dir / tag
    log_dir = run_dir / "logs"
    cap_dir = run_dir / "capture"
    meta_dir = run_dir / "meta"
    if run_dir.exists():
        shutil.rmtree(run_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    meta_dir.mkdir(parents=True, exist_ok=True)
    extra_args = list(p_args) + [
        "--train-iters", str(iters), "--seed", "42", "--log-interval", "1",
        "--enable-tilexr", "--tilexr-capture-dir", str(cap_dir), "--tilexr-probe-step-every", "1",
    ]
    psrc = cfg["pangu_source"]
    ascend_keys = ("LD_LIBRARY_PATH", "ASCEND_HOME_PATH", "ASCEND_TOOLKIT_HOME", "ASCEND_OPP_PATH", "ASCEND_CUSTOM_OPP_PATH", "ATB_HOME_PATH", "ASCEND_AICPU_PATH", "TOOLCHAIN_HOME", "PATH")
    ascend_exports = [f"export {k}={shlex.quote(os.environ[k])}" for k in ascend_keys if os.environ.get(k)]
    base_py = os.environ.get("PYTHONPATH", "")
    full_py = f"{psrc}:{base_py}" if base_py else psrc
    port = _pick_free_port(31810)
    rt_full = Path("/user/config/jobstart_hccl.json")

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
        plog = f"{lt}/plog/{base_dir.name}_{tag}/n{nr}"
        pyc = f"{lt}/pycache/{base_dir.name}_{tag}/n{nr}"
        lpy = f"{lt}/launch_omni_{base_dir.name}_{tag}_n{nr}.py"
        lines = [
            "set -uo pipefail",
            f"mkdir -p {plog!r} {pyc!r} {str(log_dir)!r} {str(meta_dir)!r}",
            "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || true",
            *ascend_exports,
            f"cd {psrc!r}",
            "for _v in $(env | awk -F= '/^(IBV_|RDMAV_|TILEXR_|PANGU_TILEXR_)/{print $1}'); do unset \"$_v\" || true; done",
            f"export PYTHONPATH={full_py!r}:\"${{PYTHONPATH:-}}\"",
            f"export PYTHONPYCACHEPREFIX={pyc!r}",
            f"export ASCEND_PROCESS_LOG_PATH={plog!r}",
            f"export RANK_TABLE_FILE={str(rt_full)!r}",
            "export HCCL_DETERMINISTIC=true",
            "export TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1",
            "export HCCL_WHITELIST_DISABLE=1",
            "export GLOO_SOCKET_IFNAME=eth0",
            "export HCCL_SOCKET_IFNAME=eth0",
            "export CUDA_DEVICE_MAX_CONNECTIONS=1",
            f"cat <<'EOF_TXR_P1' > {lpy!r}",
            lpy_body,
            "EOF_TXR_P1",
            f"export LD_PRELOAD={plib!r}",
            f"export TXR_P1_META_DIR={shlex.quote(str(meta_dir))}",
            "export PYTHONUNBUFFERED=1",
            "env | grep -E '^(LD_PRELOAD|TILEXR_|IBV_|RDMAV_|PANGU_TILEXR_)' | sort > " + shlex.quote(str(log_dir / f"env{nr}.txt")) + " || true",
            f"{shlex.quote(str(Path(py_bin).parent / 'torchrun'))} --nnodes=16 --nproc_per_node=8 --node_rank={nr} --master_addr={worker_ips[0]} --master_port={port} {shlex.quote(lpy)} " + " ".join(shlex.quote(str(x)) for x in extra_args) + f" >{shlex.quote(str(lf))} 2>&1",
            "exit $?",
        ]
        av = ["bash", "-s"] if ip == my_ip else _ssh_argv(ip, "bash -s")
        p = subprocess.Popen(av, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        p.stdin.write("\n".join(lines) + "\n")
        p.stdin.close()
        deadline = time.monotonic() + 420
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

    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as ex:
        node_rcs = dict(ex.map(launch, list(enumerate(worker_ips))))
    wall_s = round(time.monotonic() - t0, 2)
    return node_rcs, wall_s, port, run_dir, log_dir, cap_dir, meta_dir


def main():
    rcfg = json.loads(sys.argv[1])
    whl_path = rcfg["whl_path"]
    assert hashlib.sha256(Path(whl_path).read_bytes()).hexdigest() == rcfg["expected_sha"]

    vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
    if len(vc) != 16:
        print("BP1"); print(json.dumps({"aborted": "need_16_hosts", "n": len(vc)})); print("EP1"); return

    topo, rank_to_sp = _topo_16()
    pre = _probe_hosts(vc)
    all_idle = all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") for v in pre.values())
    if not all_idle:
        print("BP1"); print(json.dumps({"aborted": "not_all_16_idle", "topo": topo, "pre": {k: {"idle": v.get("idle"), "left": len(v.get("leftover") or [])} for k, v in sorted(pre.items(), key=lambda kv: int(kv[0]))}})); print("EP1"); return

    my_ip = _local_eth0_ip()
    worker_ips = [pre[str(i)]["ip"] for i in range(16)]
    py_bin = rcfg["python_bin"]

    w_inst = _install_verify(worker_ips, py_bin, whl_path)
    if not all(v.get("ok") and v.get("ver") == "0.2.12" and v.get("ll_size") == 67816 and v.get("ll_sha12") == rcfg["expected_ll_sha12"] and v.get("po_sha12") == rcfg["expected_po_sha12"] for v in w_inst.values()):
        print("BP1"); print(json.dumps({"aborted": "install_verify_fail", "w_inst_bad": {k: v for k, v in w_inst.items() if not v.get("ok")}})); print("EP1"); return
    plib = str(w_inst["0"]["plib"])

    ws = Path(rcfg["ws_root"])
    cfg = json.loads((ws / "runs/pangu32p-big24l-r2/cfg.json").read_text(encoding="utf-8"))
    cfg["local_tmp_root"] = rcfg["local_tmp_root"]
    base_dir = Path(rcfg["run_root"])
    base_dir.mkdir(parents=True, exist_ok=True)

    base_args = list(cfg["pangu_args"])
    tp = _arg_int(base_args, "--tensor-model-parallel-size", 1)
    pp = _arg_int(base_args, "--pipeline-model-parallel-size", 1)
    cp = _arg_int(base_args, "--context-parallel-size", 1)
    mbs = _arg_int(base_args, "--micro-batch-size", 1)
    orig_gbs = _arg_int(base_args, "--global-batch-size", 1)
    dp = 128 // (tp * pp * cp)
    eff_gbs = orig_gbs
    if eff_gbs % (dp * mbs) != 0:
        unit = dp * mbs
        eff_gbs = ((eff_gbs + unit - 1) // unit) * unit
    p_args = _set_gbs(base_args, eff_gbs) if eff_gbs != orig_gbs else base_args
    iters = int(rcfg.get("train_iters", 17))
    gbs_retry = False

    node_rcs, wall_s, port, run_dir, log_dir, cap_dir, meta_dir = _launch_128p(cfg, "S_128p_2plus14", p_args, iters, base_dir, worker_ips, my_ip, py_bin, plib)
    all_ok = all(v == 0 for v in node_rcs.values())

    # If pp=2 rejects num_microbatches=1, retry cleanly with eff_gbs = dp * mbs * pp (64).
    if not all_ok and eff_gbs == dp * mbs and pp > 1:
        n0_txt = (log_dir / "node0.log").read_text(encoding="utf-8", errors="replace") if (log_dir / "node0.log").is_file() else ""
        if any(k in n0_txt.lower() for k in ("microbatch", "micro_batch", "global_batch", "pipeline")):
            pre_r = _probe_hosts(worker_ips)
            if all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") for v in pre_r.values()):
                eff_gbs = dp * mbs * pp
                p_args = _set_gbs(base_args, eff_gbs)
                gbs_retry = True
                node_rcs, wall_s, port, run_dir, log_dir, cap_dir, meta_dir = _launch_128p(cfg, "S_128p_2plus14_gbs64", p_args, iters, base_dir, worker_ips, my_ip, py_bin, plib)
                all_ok = all(v == 0 for v in node_rcs.values())

    envs = [(log_dir / f"env{nr}.txt").read_text(encoding="utf-8").splitlines() if (log_dir / f"env{nr}.txt").is_file() else [] for nr in range(16)]
    loss_node, losses, times = _parse_losses(log_dir, 16)
    all_ms = [ms for _, ms in times]
    steady_ms = [ms for it, ms in times if it >= 4]
    log_scan = _scan_logs(log_dir, 16)
    observer = _summarize_observer(meta_dir, 128)
    scatter = _root_scatter_check(cap_dir)

    segs = []
    if all_ok:
        time.sleep(3.0)
        sroot = cap_dir / "segments"
        if sroot.is_dir():
            sdirs = sorted(sd for ident in sroot.iterdir() if ident.is_dir() for sd in ident.iterdir() if sd.is_dir() and (sd / "segment.json").is_file())
            for i, sd in enumerate(sdirs):
                segs.append(_analyze_seg(sd, worker_ips[0], py_bin, 128, rank_to_sp, run_pf=(i == 0)))

    err_tail = []
    if not all_ok:
        for nr in range(16):
            fp = log_dir / f"node{nr}.log"
            if not fp.is_file():
                continue
            hits = [l.strip()[:160] for l in fp.read_text(encoding="utf-8", errors="replace").splitlines() if any(k in l for k in ("Traceback", "ValueError:", "RuntimeError:", "AssertionError:", "Error:"))][-3:]
            if hits and len(err_tail) < 6:
                err_tail.append(f"[n{nr}] " + " | ".join(hits))

    post = _probe_hosts(worker_ips)
    post_ok = all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") and int(v.get("tmp_link_count", 0)) == 0 for v in post.values())

    out = {
        "topo": topo, "world_size": 128,
        "arg_info": {"tp": tp, "pp": pp, "cp": cp, "dp": dp, "mbs": mbs, "orig_gbs": orig_gbs, "eff_gbs": eff_gbs, "adjusted_gbs": (eff_gbs != orig_gbs), "gbs_retry_used": gbs_retry, "num_microbatches": eff_gbs // (dp * mbs)},
        "train_iters": iters, "port": port, "w_inst_0": w_inst.get("0"), "w_inst_all_ok": all(v.get("ok") for v in w_inst.values()),
        "all_ok": all_ok, "wall_s": wall_s, "node_rcs": node_rcs,
        "env0": envs[0], "all_envs_only_ld_preload": all(len(e) == 1 and e[0].startswith("LD_PRELOAD=") for e in envs),
        "log_scan": log_scan, "observer": observer, "root_scatter": scatter,
        "loss_node": loss_node, "loss_count": len(losses), "losses": losses,
        "iter_ms_all": _mm(all_ms, 2), "iter_ms_ge4": _mm(steady_ms, 2),
        "segs": segs, "err_tail": err_tail,
        "post_ok_16": post_ok,
        "post_16_compact": {k: {"idle": v.get("idle"), "left": len(v.get("leftover") or []), "tl": v.get("tmp_link_count")} for k, v in sorted(post.items(), key=lambda kv: int(kv[0]))},
        "run_dir": str(run_dir),
    }
    (base_dir / "p1_128p_summary.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    if len(json.dumps(out)) > 25000 and len(out.get("segs", [])) > 1:
        for sg in out["segs"][1:]:
            sg.pop("domains_summary", None)
    print("BP1"); print(json.dumps(out)); print("EP1")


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
        input=REMOTE_P1.encode("utf-8"), capture_output=True, timeout=780, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BP1\n" in so and "\nEP1" in so:
        sys.stdout.write(so.split("BP1\n", 1)[1].split("\nEP1", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
