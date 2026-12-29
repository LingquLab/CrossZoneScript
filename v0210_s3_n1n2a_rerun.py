#!/usr/bin/env python3
"""Step 3a for v0.2.10 IBVERBS=1 (2203d6a4): install on 4 workers, run Cases N1, N2a, and N2b on PanGu 32P."""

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

REMOTE_N12 = r'''#!/usr/bin/env python3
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
]

N2_WRAPPER_TMPL = r"""
import json as _txr_json, os as _txr_os, time as _txr_time
from pathlib import Path as _txr_Path
import tilexr_straggler as _txr_pkg
import tilexr_straggler.training as _txr_tr
import tilexr_straggler.segments as _txr_sg

_TXR_N2_MODE = _txr_os.environ["TXR_N2_MODE"]
_TXR_META_DIR = _txr_Path(_txr_os.environ["TXR_N2_META_DIR"])
_TXR_TRIG_EXIT = _txr_os.environ.get("TXR_N2_EXIT_TRIG", "")
_TXR_RECS = {"rank": None, "calls": [], "cal_len_end": None, "dyn_events": []}

_orig_ts = _txr_tr.training_session
def _wrap_ts(*args, **kwargs):
    kwargs["segment_steps"] = 5
    kwargs["segment_keep"] = 2 if _TXR_N2_MODE == "n2a" else 8
    return _orig_ts(*args, **kwargs)
_txr_tr.training_session = _wrap_ts
_txr_pkg.training_session = _wrap_ts

_orig_init = _txr_sg.Segments.__init__
def _wrap_init(self, *args, **kwargs):
    if _TXR_N2_MODE == "n2b":
        kwargs["auto_recalibrate_interval_s"] = 3.0
    _orig_init(self, *args, **kwargs)
    _TXR_RECS["rank"] = self.window.rank
_txr_sg.Segments.__init__ = _wrap_init

_orig_close = _txr_sg.Segments.close
def _wrap_close(self, *args, **kwargs):
    seg_no = self.number
    steps_snap = list(self.steps)
    allow_ctrl = kwargs.get("allow_control", True)
    gen_before = self.window._clock_info.get("generation")
    if _TXR_N2_MODE == "n2b" and self.window.rank == 0 and (len(steps_snap) == 1 or allow_ctrl is False) and _TXR_TRIG_EXIT:
        _cap = _txr_Path(_txr_os.environ["TXR_N2_CAP_DIR"])
        tf = _cap / ".trigger"
        tmp = _cap / ".trigger.tmp"
        tmp.write_text(_TXR_TRIG_EXIT, encoding="utf-8")
        _txr_os.replace(str(tmp), str(tf))
        _txr_time.sleep(3.2)
    elif _TXR_N2_MODE == "n2b" and (len(steps_snap) == 1 or allow_ctrl is False) and _TXR_TRIG_EXIT:
        _txr_time.sleep(3.2)
    rv = _orig_close(self, *args, **kwargs)
    gen_after = self.window._clock_info.get("generation")
    cals = self.window._clock_info.get("calibrations")
    _TXR_RECS["calls"].append({
        "seg": seg_no, "steps": steps_snap, "allow_control": allow_ctrl,
        "gen_before": gen_before, "gen_after": gen_after,
        "cal_len_after": len(cals) if isinstance(cals, list) else None,
        "dyn_count": len(self.window._clock_info.get("dynamic_events") or []),
    })
    return rv
_txr_sg.Segments.close = _wrap_close

_orig_shutdown = _txr_sg.Segments.shutdown
def _wrap_shutdown(self, *args, **kwargs):
    rv = _orig_shutdown(self, *args, **kwargs)
    cals = self.window._clock_info.get("calibrations")
    _TXR_RECS["cal_len_end"] = len(cals) if isinstance(cals, list) else None
    _TXR_RECS["dyn_events"] = list(self.window._clock_info.get("dynamic_events") or [])
    _TXR_RECS["last_segment"] = self.window._clock_info.get("last_segment")
    if self.window.rank == 0:
        _TXR_META_DIR.mkdir(parents=True, exist_ok=True)
        (_TXR_META_DIR / "wrapper_r0.json").write_text(_txr_json.dumps(_TXR_RECS, indent=1), encoding="utf-8")
    return rv
_txr_sg.Segments.shutdown = _wrap_shutdown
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
        f"c=subprocess.run([{py_bin!r},'-B','-c','import json,importlib.metadata as md,tilexr_straggler; from tilexr_straggler._libs import probe_lib_path; from pathlib import Path; p=Path(tilexr_straggler.__file__).parent/\"lib/libtile-comm.so\"; print(json.dumps({{\"ver\":md.version(\"tilexr-straggler\"),\"lc_size\":p.stat().st_size,\"plib\":str(probe_lib_path())}}))'],capture_output=True,text=True,timeout=20)\n"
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
    return {"cap_exists": True, "root_batch0_count": len(b0), "root_rank_clock_count": len(rc), "sample_b0": b0[:3], "sample_rc": rc[:3]}


def _analyze_seg(seg_dir: Path, cli_ip: str, py_bin: str, run_pf=True):
    sj = json.loads((seg_dir / "segment.json").read_text(encoding="utf-8"))
    tars = sorted(seg_dir.glob("host_*.tar"))
    sums = sorted(seg_dir.glob("host_*.node_summary.json"))
    for _ in range(40):
        if len(sums) >= len(tars):
            break
        time.sleep(0.5)
        sums = sorted(seg_dir.glob("host_*.node_summary.json"))
    gens, cal_lens, has_dyn_ev, has_dyn_key, shifts, magics = set(), set(), False, False, set(), set()
    pause_ms, sampled_out, dropped, bin_b, ustar_bad, member_cnt = [], 0, 0, 0, 0, 0
    for tp in tars:
        with tarfile.open(tp, "r:") as tf:
            for m in tf.getmembers():
                if not m.isfile():
                    continue
                member_cnt += 1
                if (m.uid, m.gid, m.uname, m.gname) != (0, 0, "", ""):
                    ustar_bad += 1
                raw = tf.extractfile(m).read()
                if m.name.endswith(".bin"):
                    bin_b += len(raw)
                    if len(raw) >= 64:
                        magics.add(raw[:7].decode("ascii", "replace"))
                        shifts.add(int(struct.unpack_from("<Q", raw, 56)[0]))
                    if len(raw) >= 64 and raw[-17] == 0x84:
                        dr, so = struct.unpack_from("<QQ", raw, len(raw) - 16)
                        dropped += dr
                        sampled_out += so
                elif m.name.endswith("clock.json"):
                    cj = json.loads(raw.decode("utf-8"))
                    gens.add(cj.get("generation"))
                    cals = cj.get("calibrations") or []
                    cal_lens.add(len(cals))
                    for c in cals:
                        gens.add(c.get("generation"))
                    if "dynamic_events" in cj:
                        has_dyn_key = True
                    if cj.get("dynamic_events"):
                        has_dyn_ev = True
                    ls = cj.get("last_segment")
                    if isinstance(ls, dict) and ls.get("pause_ms") is not None:
                        pause_ms.append(float(ls["pause_ms"]))
    sum_schemas, sum_lanes, sum_top = set(), [], []
    for sp in sums:
        so = json.loads(sp.read_text(encoding="utf-8"))
        sum_schemas.add(so.get("schema"))
        sum_lanes.append(len(so.get("lanes") or []))
        sum_top.append(len(so.get("top_slowest") or []))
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
        "seg": seg_dir.name, "layout": sj.get("layout"), "steps": sj.get("steps"),
        "sampling": sj.get("sampling"), "protected": sj.get("protected"), "cmd_id": sj.get("cmd_id"),
        "loose_ranks": len([p for p in seg_dir.iterdir() if p.name.startswith("rank")]),
        "n_tars": len(tars), "n_sums": len(sums), "member_cnt": member_cnt, "ustar_bad": ustar_bad,
        "sum_schemas": sorted(str(x) for x in sum_schemas), "sum_lanes": sum_lanes, "sum_top": sum_top,
        "magics": sorted(magics), "shifts": sorted(shifts),
        "bin_bytes": bin_b, "dropped": dropped, "sampled_out": sampled_out,
        "gens": sorted(g for g in gens if g is not None), "cal_lens": sorted(cal_lens),
        "has_dyn_events": has_dyn_ev, "has_dyn_events_key": has_dyn_key,
        "pause_ms": {"n": len(pause_ms), "min": round(min(pause_ms), 3), "med": round(statistics.median(pause_ms), 3), "max": round(max(pause_ms), 3)} if pause_ms else None,
        "analyze_rc": rc_an, "analyze_status": m.group(1) if m else "",
        "perfetto": pf,
    }


def _run_pangu(cfg, tag, iters, extra_env, wrapper_src, trig_fn, port, base_dir: Path, rt_path: Path, worker_ips, plib, pf_mode="all"):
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
        wrapper_src or "",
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
            *[f"export {k}={shlex.quote(str(v))}" for k, v in sorted(extra_env.items())],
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
        wt = threading.Thread(target=trig_fn, args=(cap_dir, log_dir, stop_watch, t0_ref, trig_events), daemon=True)
        wt.start()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        node_rcs = dict(ex.map(launch, list(enumerate(worker_ips))))
    stop_watch.set()
    if wt:
        wt.join(timeout=5)
    wall_s = round(time.monotonic() - t0_ref, 2)
    all_ok = all(v == 0 for v in node_rcs.values())
    loss_node, losses, times = _parse_losses(log_dir)
    slow_its = [[it, round(ms, 1)] for it, ms in times if ms >= 600.0]
    segs = []
    if all_ok:
        time.sleep(2.0)
        sdirs = _find_segments(cap_dir)
        for i, sd in enumerate(sdirs):
            segs.append(_analyze_seg(sd, worker_ips[0], cfg["python_bin"], run_pf=(pf_mode == "all" or (pf_mode == "first" and i == 0))))
    scatter = _root_scatter_check(cap_dir)
    wrap_meta = json.loads((meta_dir / "wrapper_r0.json").read_text(encoding="utf-8")) if (meta_dir / "wrapper_r0.json").is_file() else None
    n0_err = []
    if not all_ok:
        for _fn in ("node0.log", "node1.log", "node2.log", "node3.log"):
            _fp = log_dir / _fn
            if not _fp.is_file(): continue
            _hits = [l.strip()[:180] for l in _fp.read_text(encoding="utf-8", errors="replace").splitlines() if any(k in l for k in ("Traceback", "ValueError:", "RuntimeError:", "Error:", "error:"))][-3:]
            if _hits: n0_err.append(f"[{_fn}] " + " | ".join(_hits))
    return {
        "tag": tag, "all_ok": all_ok, "wall_s": wall_s, "node_rcs": node_rcs, "port": port,
        "env0": (log_dir / "env0.txt").read_text().splitlines() if (log_dir / "env0.txt").is_file() else [],
        "trig_events": trig_events, "exit_trig_present": (cap_dir / ".trigger").is_file(),
        "root_scatter": scatter,
        "loss_node": loss_node, "loss_count": len(losses), "losses": losses,
        "slow_its_ge600": slow_its, "wrapper_r0": wrap_meta, "segs": segs, "err_tail": n0_err,
    }


def main():
    rcfg = json.loads(sys.argv[1])
    whl_path = rcfg["whl_path"]
    assert hashlib.sha256(Path(whl_path).read_bytes()).hexdigest() == rcfg["expected_sha"]
    ws = Path(rcfg["ws_root"])
    cfg = json.loads((ws / "runs/pangu32p-big24l-r2/cfg.json").read_text(encoding="utf-8"))
    cfg["local_tmp_root"] = rcfg["local_tmp_root"]
    base_dir = Path(rcfg["run_root"])
    base_dir.mkdir(parents=True, exist_ok=True)
    idxs = rcfg["worker_indices"]
    vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
    worker_ips = [
        subprocess.run(["ip", "-4", "-o", "addr", "show", "eth0"], capture_output=True, text=True).stdout.split()[3].split("/")[0] if i == 0
        else subprocess.run(_ssh_argv(vc[i], "ip -4 -o addr show eth0"), capture_output=True, text=True, timeout=15).stdout.split()[3].split("/")[0]
        for i in idxs
    ]
    pre = _worker_idle(worker_ips)
    if not all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") for v in pre.values()):
        print("BN12"); print(json.dumps({"aborted": "not_idle", "pre": pre})); print("EN12"); return

    w_inst = _install_verify(worker_ips, rcfg["python_bin"], whl_path)
    exp_lc = rcfg.get("expected_lc_size")
    ok_lc = lambda s: (s == exp_lc) if exp_lc else (isinstance(s, int) and s > 1650000)
    if not all(v.get("ok") and v.get("ver") == "0.2.10" and ok_lc(v.get("lc_size")) for v in w_inst.values()):
        print("BN12"); print(json.dumps({"aborted": "install_verify_fail", "w_inst": w_inst, "expected_lc_size": exp_lc})); print("EN12"); return

    rt_sub = base_dir / "jobstart_hccl_sub.json"
    _slice_rt(idxs, rt_sub)
    cfg["python_bin"] = rcfg["python_bin"]
    plib = str(w_inst["0"].get("plib") or "").strip()
    if not plib or not plib.endswith("libtilexr_hccl_probe.so"):
        print("BN12"); print(json.dumps({"aborted": "probe_lib_missing", "plib": plib, "w_inst": w_inst})); print("EN12"); return

    def _wait_ready_4(timeout_s=180):
        t_dl = time.monotonic() + timeout_s
        while time.monotonic() < t_dl:
            st_i = _worker_idle(worker_ips)
            if all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") for v in st_i.values()):
                return True, st_i
            time.sleep(8)
        return False, _worker_idle(worker_ips)

    # Case N1: 0 external config + 8 deliberately injected legacy & residual C++ env vars
    n1_env = {
        "TILEXR_HCCL_PROBE_EVERY": "4",
        "TILEXR_HCCL_PROBE_FORMAT": "jsonl",
        "TILEXR_SEGMENT_BUNDLE_TAR": "0",
        "TILEXR_DYNAMIC_SYNC_INTERVAL": "5",
        "TILEXR_SAMPLE_STRIDE": "1",
        "TILEXR_CLOCK_TRANSPORT": "mte",
        "TILEXR_CLOCK_DRIFT_TRACK": "1",
        "TILEXR_HCCL_PROBE_TIME_SHIFT": "0",
    }
    ok1, pre1 = _wait_ready_4(120)
    if not ok1:
        print("BN12"); print(json.dumps({"aborted": "not_idle", "stage": "n1", "pre": pre1})); print("EN12"); return
    n1 = _run_pangu(cfg, "N1_legacy_isolated", 30, n1_env, "", None, _pick_free_port(31210), base_dir, rt_sub, worker_ips, plib, pf_mode="all")
    (base_dir / "n1_losses.json").write_text(json.dumps({"node": n1["loss_node"], "losses": n1["losses"]}), encoding="utf-8")
    n1_loss_cmp = None
    a1_log_dir = base_dir / "A1_base/logs"
    if a1_log_dir.is_dir() and n1["losses"]:
        _, a1_l, _ = _parse_losses(a1_log_dir)
        common = sorted(set(a1_l) & set(n1["losses"]))
        n1_loss_cmp = {"compared": len(common), "mismatch": len([k for k in common if a1_l[k] != n1["losses"][k]])}
    n1.pop("losses", None)

    # Case N2a: 27 steps, segment_steps=5, segment_keep=2, new params-nested .trigger schema
    ok2, pre2 = _wait_ready_4(120)
    if not ok2:
        print("BN12"); print(json.dumps({"aborted": "not_idle", "stage": "n2a", "n1": n1, "n1_loss_cmp": n1_loss_cmp, "pre": pre2})); print("EN12"); return
    t1 = json.dumps({"cmd_id": "v210-snap-recal", "actions": ["dump_snapshot", "recalibrate"]})
    t2 = json.dumps({"cmd_id": "v210-partial-samp", "actions": ["set_sampling"], "params": {"set_sampling": {"sample_stride": 1, "for_sampled_steps": 3}}})

    def watch_n2a(cap_dir: Path, log_dir: Path, stop_w, t0_r, evts):
        tf, tmp = cap_dir / ".trigger", cap_dir / ".trigger.tmp"
        stage = 0
        def _has_seg(name):
            sr = cap_dir / "segments"
            if not sr.is_dir():
                return False
            for d in sr.iterdir():
                if d.is_dir() and (d / name / "segment.json").is_file():
                    return True
            return False
        while not stop_w.is_set() and stage < 2:
            if stage == 0 and _has_seg("00000000"):
                tmp.write_text(t1, encoding="utf-8"); os.replace(str(tmp), str(tf))
                evts.append({"name": "snap_recal_for_seg1", "wall_s": round(time.monotonic() - t0_r, 3)})
                stage = 1; continue
            if stage == 1 and _has_seg("00000002"):
                tmp.write_text(t2, encoding="utf-8"); os.replace(str(tmp), str(tf))
                evts.append({"name": "partial_samp_for_seg3", "wall_s": round(time.monotonic() - t0_r, 3)})
                stage = 2; continue
            stop_w.wait(0.05)

    n2a = _run_pangu(
        cfg, "N2a_piggyback", 27,
        {"TXR_N2_MODE": "n2a", "TXR_N2_META_DIR": str(base_dir / "N2a_piggyback/meta"), "PYTHONUNBUFFERED": "1"},
        N2_WRAPPER_TMPL, watch_n2a, _pick_free_port(31250), base_dir, rt_sub, worker_ips, plib, pf_mode="all",
    )
    n2a.pop("losses", None)

    post = _worker_idle(worker_ips)
    out = {"w_inst": w_inst, "n1_loss_cmp": n1_loss_cmp, "n1": n1, "n2a": n2a, "post_idle": post}
    (base_dir / "n1n2a_rerun_summary.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("BN12"); print(json.dumps(out)); print("EN12")


if __name__ == "__main__":
    main()
'''


def _clean(t: object, lim: int = 300) -> str:
    s = CTRL_RE.sub("?", str(t).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= lim else s[:lim] + "...[trunc]"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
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
        input=REMOTE_N12.encode("utf-8"), capture_output=True, timeout=780, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BN12\n" in so and "EN12" in so:
        sys.stdout.write(so.split("BN12\n", 1)[1].split("EN12", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())