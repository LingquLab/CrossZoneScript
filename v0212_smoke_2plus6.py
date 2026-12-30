#!/usr/bin/env python3
"""Cross-dual-SP 2+6 (16P+48P = 64P) PanGu smoke acceptance for tilexr_straggler v0.2.12 (fd348e0a).

Strictly restricted to worker_indices = [0..7]; never probes, SSHs, or touches worker indices >= 8.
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

REMOTE_SMOKE = r'''#!/usr/bin/env python3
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

ALLOWED_IDXS = (0, 1, 2, 3, 4, 5, 6, 7)
ITER_RE = re.compile(r"iteration\s+(\d+)\s*/\s*(\d+)")
DOWNGRADE_WARN = "\u5e38\u9a7b\u6162\u94fe\u8def\u63a2\u6d4b\u8df3\u8fc7\uff1a\u5f53\u524d\u62d3\u6251\u5b58\u5728\u975e {8, 16, 32, 64, 128} \u89c4\u6a21\u5e38\u9a7b\u57df\uff0c\u5df2\u5e73\u6ed1\u9000\u56de\u7eaf\u88ab\u52a8\u91c7\u96c6"

OBSERVER_WRAPPER = r"""
import inspect as _txr_inspect, json as _txr_json, os as _txr_os
from pathlib import Path as _txr_Path
import tilexr_straggler as _txr_pkg
import tilexr_straggler.training as _txr_tr
import tilexr_straggler.segments as _txr_sg
import tilexr_straggler.link_check as _txr_lc

_TXR_META_DIR = _txr_Path(_txr_os.environ["TXR_S_META_DIR"])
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
    "last_segment": None,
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
    # Default zero-arg PanGu link_check_profile path: never pass link_check_profile/backend/on_link_check.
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
    _TXR_REC["last_segment"] = self.window._clock_info.get("last_segment")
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


def _topo_of_nodes(idxs):
    rt = json.loads(Path("/user/config/jobstart_hccl.json").read_bytes())
    by_node = {}
    net_layers = set()
    for d in rt.get("rank_list", []):
        ni = int(str(d["rank_id"])) // 8
        if ni in idxs:
            lvs = d.get("level_list") or []
            for lv in lvs:
                if lv.get("net_layer") is not None:
                    net_layers.add(int(lv["net_layer"]))
            if ni not in by_node:
                by_node[ni] = next((str(lv.get("net_instance_id", "")) for lv in lvs if int(lv.get("net_layer", -1)) == 1), "")
    sp_of = {str(k): v[:8] for k, v in sorted(by_node.items())}
    groups = {}
    for k, v in sorted(by_node.items()):
        groups.setdefault(v[:16], []).append(k)
    sizes_nodes = sorted(len(vs) for vs in groups.values())
    return {
        "sp_of": sp_of,
        "l1_groups": {k: vs for k, vs in sorted(groups.items())},
        "sp_sizes_ranks": {k[:8]: len(vs) * 8 for k, vs in sorted(groups.items())},
        "is_2plus6": sizes_nodes == [2, 6],
        "net_layers": sorted(net_layers),
    }


def _slice_rt(idxs, out_path: Path):
    rt = json.loads(Path("/user/config/jobstart_hccl.json").read_bytes())
    wanted = {i * 8 + lr for i in idxs for lr in range(8)}
    rl = sorted(
        [d for d in rt.get("rank_list", []) if int(str(d["rank_id"])) in wanted],
        key=lambda x: int(str(x["rank_id"])),
    )
    assert len(rl) == len(idxs) * 8, f"expected {len(idxs) * 8} ranks, got {len(rl)}"
    out_rl = []
    rank_to_sp = {}
    for ni, d in enumerate(rl):
        l1 = next((str(lv.get("net_instance_id", "")) for lv in (d.get("level_list") or []) if int(lv.get("net_layer", -1)) == 1), "")
        rank_to_sp[ni] = l1[:8]
        nd = dict(d)
        nd["rank_id"] = str(ni)
        out_rl.append(nd)
    rt_sub = dict(rt)
    rt_sub["rank_count"] = str(len(out_rl))
    rt_sub["rank_list"] = out_rl
    out_path.write_text(json.dumps(rt_sub), encoding="utf-8")
    return rank_to_sp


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
        "tl=[]\n"
        "for root in Path('/tmp').glob('tilexr-link-*'):\n"
        "  for p in root.rglob('*'):\n"
        "    if p.is_file(): tl.append(str(p))\n"
        "print('BC'); print(json.dumps({'host':os.uname().nodename.split('.')[0],'idle':idle,'leftover':left,'tmp_link_count':len(tl)})); print('EC')\n"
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


def _arg_int(args, flag, default):
    for i, a in enumerate(args):
        if a == flag and i + 1 < len(args):
            return int(args[i + 1])
    return default


def _adjust_pangu_args_for_world(base_args, world_size):
    args = list(base_args)
    tp = _arg_int(args, "--tensor-model-parallel-size", 1)
    pp = _arg_int(args, "--pipeline-model-parallel-size", 1)
    cp = _arg_int(args, "--context-parallel-size", 1)
    mbs = _arg_int(args, "--micro-batch-size", 1)
    gbs = _arg_int(args, "--global-batch-size", 1)
    denom = tp * pp * cp
    dp = world_size // denom if denom > 0 and world_size % denom == 0 else 0
    adjusted = False
    eff_gbs = gbs
    if dp > 0 and (gbs % (dp * mbs) != 0):
        unit = dp * mbs
        eff_gbs = ((gbs + unit - 1) // unit) * unit
        for i, a in enumerate(args):
            if a == "--global-batch-size" and i + 1 < len(args):
                args[i + 1] = str(eff_gbs)
                adjusted = True
                break
    return args, {"tp": tp, "pp": pp, "cp": cp, "dp": dp, "mbs": mbs, "orig_gbs": gbs, "eff_gbs": eff_gbs, "adjusted_gbs": adjusted}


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
    warn_nodes = []
    auto_nodes, sel_nodes = [], []
    rdma_samples = []
    link_log_hits = []
    fallback_hits = []
    comm_init_hits = []
    for nr in range(n_nodes):
        lp = log_dir / f"node{nr}.log"
        if not lp.is_file():
            continue
        txt = lp.read_text(encoding="utf-8", errors="replace")
        lines = txt.splitlines()
        if DOWNGRADE_WARN in txt:
            warn_nodes.append(nr)
        has_auto = False
        has_sel = False
        for ln in lines:
            s = ln.strip()
            if "Auto-discovered RDMA NIC" in s and "hrn5_0" in s:
                has_auto = True
                if len(rdma_samples) < 4:
                    rdma_samples.append(f"[n{nr}] {s[:180]}")
            if "RDMA selected" in s and "hrn5_0" in s and "standard verbs Host submission" in s:
                has_sel = True
                if len(rdma_samples) < 6:
                    rdma_samples.append(f"[n{nr}] {s[:180]}")
            if "TileXRCommInit" in s and len(comm_init_hits) < 4:
                comm_init_hits.append(f"[n{nr}] {s[:180]}")
            if any(k in s for k in ("TxrLinkInitAndPrime", "TxrLinkDestroy", "libtilexr-link.so")):
                if len(link_log_hits) < 6:
                    link_log_hits.append(f"[n{nr}] {s[:180]}")
            if "fallback" in s.lower() and "rdma" in s.lower():
                if len(fallback_hits) < 6:
                    fallback_hits.append(f"[n{nr}] {s[:180]}")
        if has_auto:
            auto_nodes.append(nr)
        if has_sel:
            sel_nodes.append(nr)
    return {
        "downgrade_warn_nodes": warn_nodes,
        "downgrade_warn_count": len(warn_nodes),
        "rdma_auto_hrn5_0_nodes": auto_nodes,
        "rdma_selected_std_verbs_nodes": sel_nodes,
        "rdma_samples": rdma_samples,
        "comm_init_samples": comm_init_hits,
        "link_log_hits": link_log_hits,
        "rdma_fallback_hits": fallback_hits,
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
    for _ in range(40):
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
    domain_keys_sample = {}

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
                    cals = cj.get("calibrations") or []
                    cal_lens.add(len(cals))
                    ls = cj.get("last_segment")
                    if isinstance(ls, dict) and ls.get("pause_ms") is not None:
                        pause_ms.append(float(ls["pause_ms"]))
                    for dm in cj.get("domains") or []:
                        lv = dm.get("level")
                        bk = dm.get("backend")
                        tr = dm.get("transport")
                        mem_cnt = len(dm.get("members") or [])
                        if lv == 0:
                            l0_backends.add(str(bk))
                        elif lv == 1:
                            l1_backends.add(str(bk))
                            l1_transports.add(str(tr))
                        dk = f"L{lv}_ldr{dm.get('leader')}_m{mem_cnt}_bk{bk}"
                        if str(lv) not in domain_keys_sample:
                            domain_keys_sample[str(lv)] = sorted(dm.keys())
                        acc = dom_acc.setdefault(dk, {
                            "level": lv, "leader": dm.get("leader"), "member_count": mem_cnt,
                            "sp": sp if lv == 0 else "cross",
                            "backend": str(bk), "transport": set(),
                            "error_cycles": [], "max_error_ns": [],
                            "create_ms": [], "measure_ms": [], "destroy_ms": [],
                        })
                        acc["transport"].add(str(tr))
                        if isinstance(dm.get("error_cycles"), (int, float)):
                            acc["error_cycles"].append(float(dm["error_cycles"]))
                        if isinstance(dm.get("max_error_ns"), (int, float)):
                            acc["max_error_ns"].append(float(dm["max_error_ns"]))
                        for sk, tk in (("create_ns", "create_ms"), ("measure_ns", "measure_ms"), ("destroy_ns", "destroy_ms")):
                            if isinstance(dm.get(sk), (int, float)):
                                acc[tk].append(float(dm[sk]) / 1e6)

    dom_summary = {}
    for dk, a in sorted(dom_acc.items()):
        dom_summary[dk] = {
            "level": a["level"], "leader": a["leader"], "member_count": a["member_count"],
            "sp": a["sp"], "backend": a["backend"], "transports": sorted(a["transport"]),
            "error_cycles": _mm(a["error_cycles"], 1),
            "max_error_ns": _mm(a["max_error_ns"], 1),
            "create_ms": _mm(a["create_ms"], 3),
            "measure_ms": _mm(a["measure_ms"], 3),
            "destroy_ms": _mm(a["destroy_ms"], 3),
        }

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

    missing = sorted(set(range(world_size)) - present_ranks)
    return {
        "seg": seg_dir.name, "layout": sj.get("layout"), "steps": sj.get("steps"),
        "loose_ranks": loose_ranks,
        "n_tars": len(tars), "n_sums": len(sums), "n_lsums": len(lsums),
        "n_ranks": len(present_ranks), "missing_ranks": missing[:8],
        "ustar_bad": ustar_bad, "magics": sorted(magics), "shifts": sorted(shifts),
        "bin_bytes": bin_bytes, "clk_bytes": clk_bytes,
        "dropped": dropped, "sampled_out": sampled_out,
        "cal_lens": sorted(cal_lens), "gens_uniform": len(gens) == 1,
        "pause_ms": _mm(pause_ms, 3),
        "l0_backends": sorted(l0_backends), "l1_backends": sorted(l1_backends), "l1_transports": sorted(l1_transports),
        "error_ns_by_sp": {k: _mm(v, 1) for k, v in sorted(err_by_sp.items())},
        "domains_summary": dom_summary,
        "domain_keys_sample": domain_keys_sample,
        "analyze_rc": rc_an, "analyze_status": m.group(1) if m else "",
        "perfetto": pf,
    }


def _summarize_observer(meta_dir: Path, world_size: int):
    files = sorted(meta_dir.glob("rank*.json"))
    if not files:
        return {"n_files": 0}
    recs = [json.loads(p.read_text(encoding="utf-8")) for p in files]
    return {
        "n_files": len(recs),
        "expected": world_size,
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


def main():
    rcfg = json.loads(sys.argv[1])
    idxs = [int(x) for x in rcfg["worker_indices"]]
    # HARD RED LINE: strictly worker-0..7 only.
    assert idxs == list(ALLOWED_IDXS) and all(0 <= i <= 7 for i in idxs), f"forbidden worker indices: {idxs}"
    vc_all = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
    assert len(vc_all) >= 8, f"need >=8 VC_WORKER_HOSTS, got {len(vc_all)}"
    vc = vc_all[:8]  # Hard slice: indices >= 8 are completely unreachable from this script.

    whl_path = rcfg["whl_path"]
    whl_sha = hashlib.sha256(Path(whl_path).read_bytes()).hexdigest()
    assert whl_sha == rcfg["expected_sha"], f"wheel sha mismatch: {whl_sha}"

    ws = Path(rcfg["ws_root"])
    cfg = json.loads((ws / "runs/pangu32p-big24l-r2/cfg.json").read_text(encoding="utf-8"))
    cfg["local_tmp_root"] = rcfg["local_tmp_root"]
    py_bin = rcfg["python_bin"]
    base_dir = Path(rcfg["run_root"])
    base_dir.mkdir(parents=True, exist_ok=True)

    topo = _topo_of_nodes(set(idxs))
    my_ip = _local_eth0_ip()
    worker_ips = [
        my_ip if i == 0 else subprocess.run(_ssh_argv(vc[i], "ip -4 -o addr show eth0"), capture_output=True, text=True, timeout=15).stdout.split()[3].split("/")[0]
        for i in idxs
    ]

    pre = _worker_idle_and_tmp(worker_ips)
    if not all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") for v in pre.values()):
        print("BSK"); print(json.dumps({"aborted": "not_idle_w0_7", "topo": topo, "pre": pre})); print("ESK"); return

    w_inst = _install_verify(worker_ips, py_bin, whl_path)
    exp_ll = rcfg["expected_ll_sha12"]
    exp_po = rcfg["expected_po_sha12"]
    if not all(v.get("ok") and v.get("ver") == "0.2.12" and v.get("ll_size") == 67816 and v.get("ll_sha12") == exp_ll and v.get("po_sha12") == exp_po for v in w_inst.values()):
        print("BSK"); print(json.dumps({"aborted": "install_verify_fail", "topo": topo, "w_inst": w_inst})); print("ESK"); return
    plib = str(w_inst["0"]["plib"])

    rt_sub = base_dir / "jobstart_hccl_sub.json"
    rank_to_sp = _slice_rt(idxs, rt_sub)
    world_size = len(worker_ips) * 8
    iters = int(rcfg.get("train_iters", 17))
    p_args, arg_info = _adjust_pangu_args_for_world(cfg["pangu_args"], world_size)
    extra_args = p_args + [
        "--train-iters", str(iters), "--seed", "42", "--log-interval", "1",
        "--enable-tilexr", "--tilexr-capture-dir", "", "--tilexr-probe-step-every", "1",
    ]

    tag = "S_2plus6_default"
    run_dir = base_dir / tag
    log_dir = run_dir / "logs"
    cap_dir = run_dir / "capture"
    meta_dir = run_dir / "meta"
    if run_dir.exists():
        shutil.rmtree(run_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    meta_dir.mkdir(parents=True, exist_ok=True)
    extra_args[extra_args.index("--tilexr-capture-dir") + 1] = str(cap_dir)

    psrc = cfg["pangu_source"]
    ascend_keys = ("LD_LIBRARY_PATH", "ASCEND_HOME_PATH", "ASCEND_TOOLKIT_HOME", "ASCEND_OPP_PATH", "ASCEND_CUSTOM_OPP_PATH", "ATB_HOME_PATH", "ASCEND_AICPU_PATH", "TOOLCHAIN_HOME", "PATH")
    ascend_exports = [f"export {k}={shlex.quote(os.environ[k])}" for k in ascend_keys if os.environ.get(k)]
    base_py = os.environ.get("PYTHONPATH", "")
    full_py = f"{psrc}:{base_py}" if base_py else psrc
    port = _pick_free_port(31610)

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
            f"export RANK_TABLE_FILE={str(rt_sub)!r}",
            "export HCCL_DETERMINISTIC=true",
            "export TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1",
            "export HCCL_WHITELIST_DISABLE=1",
            "export GLOO_SOCKET_IFNAME=eth0",
            "export HCCL_SOCKET_IFNAME=eth0",
            "export CUDA_DEVICE_MAX_CONNECTIONS=1",
            f"cat <<'EOF_TXR_S' > {lpy!r}",
            lpy_body,
            "EOF_TXR_S",
            f"export LD_PRELOAD={plib!r}",
            f"export TXR_S_META_DIR={shlex.quote(str(meta_dir))}",
            "export PYTHONUNBUFFERED=1",
            "env | grep -E '^(LD_PRELOAD|TILEXR_|IBV_|RDMAV_|PANGU_TILEXR_)' | sort > " + shlex.quote(str(log_dir / f"env{nr}.txt")) + " || true",
            f"{shlex.quote(str(Path(py_bin).parent / 'torchrun'))} --nnodes={len(worker_ips)} --nproc_per_node=8 --node_rank={nr} --master_addr={worker_ips[0]} --master_port={port} {shlex.quote(lpy)} " + " ".join(shlex.quote(str(x)) for x in extra_args) + f" >{shlex.quote(str(lf))} 2>&1",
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

    with concurrent.futures.ThreadPoolExecutor(max_workers=len(worker_ips)) as ex:
        node_rcs = dict(ex.map(launch, list(enumerate(worker_ips))))
    wall_s = round(time.monotonic() - t0, 2)
    all_ok = all(v == 0 for v in node_rcs.values())

    envs_summary = {}
    for nr in range(len(worker_ips)):
        ep = log_dir / f"env{nr}.txt"
        envs_summary[str(nr)] = ep.read_text(encoding="utf-8").splitlines() if ep.is_file() else []

    loss_node, losses, times = _parse_losses(log_dir, len(worker_ips))
    all_ms = [ms for _, ms in times]
    steady_ms = [ms for it, ms in times if it >= 4]
    log_scan = _scan_logs(log_dir, len(worker_ips))
    observer = _summarize_observer(meta_dir, world_size)
    scatter = _root_scatter_check(cap_dir)

    segs = []
    if all_ok:
        time.sleep(2.5)
        sroot = cap_dir / "segments"
        if sroot.is_dir():
            sdirs = sorted(sd for ident in sroot.iterdir() if ident.is_dir() for sd in ident.iterdir() if sd.is_dir() and (sd / "segment.json").is_file())
            for i, sd in enumerate(sdirs):
                segs.append(_analyze_seg(sd, worker_ips[0], py_bin, world_size, rank_to_sp, run_pf=(i == 0)))

    err_tail = []
    if not all_ok:
        for nr in range(len(worker_ips)):
            fp = log_dir / f"node{nr}.log"
            if not fp.is_file():
                continue
            hits = [l.strip()[:180] for l in fp.read_text(encoding="utf-8", errors="replace").splitlines() if any(k in l for k in ("Traceback", "ValueError:", "RuntimeError:", "AssertionError:", "Error:", "error:"))][-4:]
            if hits:
                err_tail.append(f"[n{nr}] " + " | ".join(hits))

    post = _worker_idle_and_tmp(worker_ips)
    post_ok = all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") and int(v.get("tmp_link_count", 0)) == 0 for v in post.values())

    out = {
        "topo": topo,
        "worker_indices": idxs,
        "world_size": world_size,
        "arg_info": arg_info,
        "train_iters": iters,
        "port": port,
        "w_inst_0": w_inst.get("0"),
        "w_inst_all_ok": all(v.get("ok") for v in w_inst.values()),
        "all_ok": all_ok,
        "wall_s": wall_s,
        "node_rcs": node_rcs,
        "env0": envs_summary.get("0", []),
        "all_envs_only_ld_preload": all(len(v) == 1 and v[0].startswith("LD_PRELOAD=") for v in envs_summary.values()),
        "log_scan": log_scan,
        "observer": observer,
        "root_scatter": scatter,
        "loss_node": loss_node,
        "loss_count": len(losses),
        "losses": losses,
        "iter_ms_all": _mm(all_ms, 2),
        "iter_ms_ge4": _mm(steady_ms, 2),
        "segs": segs,
        "err_tail": err_tail,
        "post_idle_w0_7": post,
        "post_ok_w0_7": post_ok,
        "run_dir": str(run_dir),
    }
    (base_dir / "v0212_smoke_2plus6_summary.json").write_text(json.dumps(out, indent=1), encoding="utf-8")

    # Keep stdout strictly < 25 KB while retaining all core evidence.
    if len(json.dumps(out)) > 24000:
        for seg in out.get("segs", []):
            seg.pop("domain_keys_sample", None)
        if len(json.dumps(out)) > 24000 and len(out.get("segs", [])) > 1:
            for seg in out["segs"][1:]:
                seg.pop("domains_summary", None)
    print("BSK"); print(json.dumps(out)); print("ESK")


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
        input=REMOTE_SMOKE.encode("utf-8"), capture_output=True, timeout=660, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BSK\n" in so and "\nESK" in so:
        sys.stdout.write(so.split("BSK\n", 1)[1].split("\nESK", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
