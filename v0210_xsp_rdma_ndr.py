#!/usr/bin/env python3
"""Cross-superpod 2-SP balanced 32P ([0,1] SP-A + [4,5] SP-B) v0.2.10 (2203d6a4) rdma_ndr PanGu acceptance."""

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

REMOTE_XSP = r'''#!/usr/bin/env python3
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


def _local_eth0_ip():
    return subprocess.run(["ip", "-4", "-o", "addr", "show", "eth0"], capture_output=True, text=True).stdout.split()[3].split("/")[0]


def _ssh_argv(ip, cmd):
    return [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR",
        f"root@{ip}", cmd,
    ]


def _run(argv, timeout=180):
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or ""), (p.stderr or "")
    except Exception as exc:
        return -1, "", str(exc)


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
    by_rank = {int(str(d["rank_id"])): d for d in rt.get("rank_list", [])}
    rl_sub = []
    l1_seen = {}
    rid = 0
    for wi in idxs:
        d0 = by_rank[wi * 8]
        l1 = next((str(lv.get("net_instance_id")) for lv in (d0.get("level_list") or []) if int(lv.get("net_layer")) == 1), "unknown")
        l1_seen.setdefault(l1, []).append(wi)
        for lr in range(8):
            orig = dict(by_rank[wi * 8 + lr])
            orig["rank_id"] = str(rid)
            rl_sub.append(orig)
            rid += 1
    rt_sub = dict(rt)
    rt_sub["rank_count"] = str(len(rl_sub))
    rt_sub["rank_list"] = rl_sub
    out_path.write_text(json.dumps(rt_sub), encoding="utf-8")
    return {k[:16]: v for k, v in sorted(l1_seen.items())}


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


def _stats(vals):
    if not vals:
        return None
    return {
        "n": len(vals),
        "mean": round(statistics.mean(vals), 3),
        "median": round(statistics.median(vals), 3),
        "min": round(min(vals), 3),
        "max": round(max(vals), 3),
        "stdev": round(statistics.stdev(vals), 3) if len(vals) > 1 else 0.0,
    }


def _mm(vals):
    if not vals:
        return None
    return {"n": len(vals), "min": round(min(vals), 2), "med": round(statistics.median(vals), 2), "max": round(max(vals), 2)}


def _analyze_seg(seg_dir: Path, cli_ip: str, py_bin: str, world_size: int, run_pf=True):
    sj = json.loads((seg_dir / "segment.json").read_text(encoding="utf-8"))
    tars = sorted(seg_dir.glob("host_*.tar"))
    sums = sorted(seg_dir.glob("host_*.node_summary.json"))
    for _ in range(40):
        if len(sums) >= len(tars):
            break
        time.sleep(0.5)
        sums = sorted(seg_dir.glob("host_*.node_summary.json"))
    half = world_size // 2
    l0_backends, l1_backends, l1_transports = set(), set(), set()
    err_spa, err_spb, err_all = [], [], []
    gens, cal_lens, has_dyn_key, shifts, magics = set(), set(), False, set(), set()
    pause_ms, sampled_out, dropped, bin_b, clk_b, ustar_bad = [], 0, 0, 0, 0, 0
    r0_domains, spb_domains, r0_timings = None, None, None
    for tp in tars:
        with tarfile.open(tp, "r:") as tf:
            for m in tf.getmembers():
                if not m.isfile():
                    continue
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
                    clk_b += len(raw)
                    cj = json.loads(raw.decode("utf-8"))
                    rk = cj.get("rank")
                    if rk is None:
                        mr = re.search(r"rank(\d+)/clock\.json", m.name)
                        rk = int(mr.group(1)) if mr else -1
                    en = cj.get("error_ns")
                    if isinstance(en, (int, float)):
                        err_all.append(en)
                        if 0 <= rk < half:
                            err_spa.append(en)
                        elif rk >= half:
                            err_spb.append(en)
                    for dm in cj.get("domains") or []:
                        if dm.get("level") == 0:
                            l0_backends.add(dm.get("backend"))
                        elif dm.get("level") == 1:
                            l1_backends.add(dm.get("backend"))
                            l1_transports.add(dm.get("transport"))
                    if rk == 0:
                        r0_timings = cj.get("timings_ns")
                        r0_domains = [{k: dm.get(k) for k in ("level", "leader", "transport", "backend", "error_cycles", "create_ns", "measure_ns", "destroy_ns")} for dm in (cj.get("domains") or [])]
                    if rk == half:
                        spb_domains = [{k: dm.get(k) for k in ("level", "leader", "transport", "backend", "error_cycles", "create_ns", "measure_ns", "destroy_ns")} for dm in (cj.get("domains") or [])]
                    gens.add(cj.get("generation"))
                    cals = cj.get("calibrations") or []
                    cal_lens.add(len(cals))
                    if "dynamic_events" in cj:
                        has_dyn_key = True
                    ls = cj.get("last_segment")
                    if isinstance(ls, dict) and ls.get("pause_ms") is not None:
                        pause_ms.append(float(ls["pause_ms"]))
    rc_an, out_an, _ = _run_cli(cli_ip, py_bin, ["analyze-hccl", "--minimum-ns", "1000000", "--marker-noise-ns", "10000", str(seg_dir)], timeout=180)
    m_st = re.search(r'"status"\s*:\s*"([^"]+)"', out_an)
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
        "loose_ranks": len([p for p in seg_dir.iterdir() if p.name.startswith("rank")]),
        "n_tars": len(tars), "n_sums": len(sums), "ustar_bad": ustar_bad,
        "magics": sorted(magics), "shifts": sorted(shifts),
        "bin_bytes": bin_b, "clk_bytes": clk_b, "dropped": dropped, "sampled_out": sampled_out,
        "l0_backends": sorted(str(x) for x in l0_backends),
        "l1_backends": sorted(str(x) for x in l1_backends),
        "l1_transports": sorted(str(x) for x in l1_transports),
        "error_ns_spa": _mm(err_spa), "error_ns_spb": _mm(err_spb), "error_ns_all": _mm(err_all),
        "gens": sorted(g for g in gens if g is not None), "cal_lens": sorted(cal_lens),
        "has_dyn_events_key": has_dyn_key,
        "pause_ms": _mm(pause_ms),
        "r0_domains": r0_domains, "spb_domains": spb_domains, "r0_timings_ns": r0_timings,
        "analyze_rc": rc_an, "analyze_status": m_st.group(1) if m_st else "",
        "perfetto": pf,
    }


def _root_scatter_check(cap_dir: Path):
    if not cap_dir.is_dir():
        return {"cap_exists": False, "root_batch0_count": 0, "root_rank_clock_count": 0}
    return {
        "cap_exists": True,
        "root_batch0_count": len(list(cap_dir.glob("batch0-rank*.json"))),
        "root_rank_clock_count": len(list(cap_dir.glob("rank*/clock.json"))),
    }


def _run_round(cfg, tag, enable_tilexr, iters, step_every, port, base_dir: Path, rt_path: Path, worker_ips, plib, pf_mode="none", analyze_segs=False):
    psrc = cfg["pangu_source"]
    run_dir = base_dir / tag
    log_dir = run_dir / "logs"
    cap_dir = run_dir / "capture"
    if run_dir.exists():
        shutil.rmtree(run_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    extra_args = list(cfg["pangu_args"]) + ["--train-iters", str(iters), "--seed", "42", "--log-interval", "1"]
    if enable_tilexr:
        extra_args += ["--enable-tilexr", "--tilexr-capture-dir", str(cap_dir), "--tilexr-probe-step-every", str(step_every)]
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
        "sys.argv=['PanGu.entrypoints.pretrain_omni']+sys.argv[1:]",
        "runpy.run_module('PanGu.entrypoints.pretrain_omni',run_name='__main__')",
    ])
    my_ip = _local_eth0_ip()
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
            f"mkdir -p {plog!r} {pyc!r} {str(log_dir)!r}",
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
            f"export LD_PRELOAD={plib!r}" if enable_tilexr else "unset LD_PRELOAD || true",
            "env | grep -E '^(LD_PRELOAD|TILEXR_|IBV_|RDMAV_)' | sort > " + shlex.quote(str(log_dir / f"env{nr}.txt")) + " || true",
            f"torchrun --nnodes={len(worker_ips)} --nproc_per_node=8 --node_rank={nr} --master_addr={worker_ips[0]} --master_port={port} {shlex.quote(lpy)} " + " ".join(shlex.quote(str(x)) for x in extra_args) + f" >{shlex.quote(str(lf))} 2>&1",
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
    loss_node, losses, times = _parse_losses(log_dir)
    all_ms = [ms for _, ms in times]
    steady_ms = [ms for it, ms in times if it > 5]
    segs = []
    if enable_tilexr and all_ok and analyze_segs:
        time.sleep(2.0)
        sroot = cap_dir / "segments"
        if sroot.is_dir():
            sdirs = sorted(sd for ident in sroot.iterdir() if ident.is_dir() for sd in ident.iterdir() if sd.is_dir() and (sd / "segment.json").is_file())
            for i, sd in enumerate(sdirs):
                segs.append(_analyze_seg(sd, worker_ips[0], cfg["python_bin"], len(worker_ips) * 8, run_pf=(pf_mode == "all" or (pf_mode == "first" and i == 0))))
    rdma_logs = []
    if enable_tilexr:
        for fn in ("node0.log", "node2.log"):
            fp = log_dir / fn
            if fp.is_file():
                hits = [l.strip()[:180] for l in fp.read_text(encoding="utf-8", errors="replace").splitlines() if any(k in l for k in ("RDMA selected", "Auto-discovered RDMA", "rdma_ndr", "TileXR", "fallback"))]
                if hits:
                    rdma_logs.append(f"[{fn}] " + " | ".join(hits[-4:]))
    err_tail = []
    if not all_ok:
        for fn in ("node0.log", "node1.log", "node2.log", "node3.log"):
            fp = log_dir / fn
            if fp.is_file():
                hits = [l.strip()[:180] for l in fp.read_text(encoding="utf-8", errors="replace").splitlines() if any(k in l for k in ("Traceback", "RuntimeError:", "ValueError:", "Error:"))][-3:]
                if hits:
                    err_tail.append(f"[{fn}] " + " | ".join(hits))
    return {
        "tag": tag, "enable_tilexr": enable_tilexr, "iters": iters, "step_every": step_every,
        "all_ok": all_ok, "wall_s": wall_s, "node_rcs": node_rcs, "port": port,
        "env0": (log_dir / "env0.txt").read_text().splitlines() if (log_dir / "env0.txt").is_file() else [],
        "loss_node": loss_node, "loss_count": len(losses), "losses": losses,
        "times_all": _stats(all_ms), "times_steady_gt5": _stats(steady_ms),
        "slow_its_ge600": [[it, round(ms, 1)] for it, ms in times if ms >= 600.0],
        "root_scatter": _root_scatter_check(cap_dir) if enable_tilexr else None,
        "rdma_logs": rdma_logs, "segs": segs, "err_tail": err_tail,
    }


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
    idxs = rcfg["worker_indices"]
    vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
    worker_ips = [
        _local_eth0_ip() if i == 0
        else subprocess.run(_ssh_argv(vc[i], "ip -4 -o addr show eth0"), capture_output=True, text=True, timeout=15).stdout.split()[3].split("/")[0]
        for i in idxs
    ]
    pre = _worker_idle(worker_ips)
    if not all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") for v in pre.values()):
        print("BXSP"); print(json.dumps({"aborted": "not_idle", "pre": pre})); print("EXSP"); return
    w_inst = _install_verify(worker_ips, rcfg["python_bin"], whl_path)
    exp_lc = rcfg.get("expected_lc_size")
    if not all(v.get("ok") and v.get("ver") == "0.2.10" and v.get("lc_size") == exp_lc for v in w_inst.values()):
        print("BXSP"); print(json.dumps({"aborted": "install_verify_fail", "w_inst": w_inst})); print("EXSP"); return
    plib = str(w_inst["0"].get("plib") or "").strip()
    if not plib or not plib.endswith("libtilexr_hccl_probe.so"):
        print("BXSP"); print(json.dumps({"aborted": "probe_lib_missing", "plib": plib})); print("EXSP"); return

    rt_sub = base_dir / "jobstart_hccl_sub.json"
    sp_map = _slice_rt(idxs, rt_sub)

    # X1: 30 iters every=1, zero low-level env, verifies rdma_ndr + full segments + pause_ms + export_root=False
    x1 = _run_round(cfg, "X1_xsp_30e1", True, 30, 1, _pick_free_port(31310), base_dir, rt_sub, worker_ips, plib, pf_mode="first", analyze_segs=True)
    # X2: A1 -> C_xsp_60e10 -> A2 (60 iters every=10, symmetric cross-SP overhead + loss parity)
    a1 = _run_round(cfg, "A1_base", False, 60, 10, _pick_free_port(31340), base_dir, rt_sub, worker_ips, plib)
    c1 = _run_round(cfg, "C_xsp_60e10", True, 60, 10, _pick_free_port(31370), base_dir, rt_sub, worker_ips, plib, pf_mode="none", analyze_segs=True)
    a2 = _run_round(cfg, "A2_base", False, 60, 10, _pick_free_port(31400), base_dir, rt_sub, worker_ips, plib)

    def cmp_loss(b, t):
        common = sorted(set(b) & set(t))
        return {"compared": len(common), "mismatch": len([k for k in common if b[k] != t[k]])}
    loss_cmp = {"C_vs_A1": cmp_loss(a1["losses"], c1["losses"]), "A2_vs_A1": cmp_loss(a1["losses"], a2["losses"])}
    a30_p = ws / "runs/v028-32p-v1-r1/A30_base/logs/node3.log"
    if a30_p.is_file() and x1["losses"]:
        a30_l = {}
        for ln in a30_p.read_text(encoding="utf-8", errors="replace").splitlines():
            mi = ITER_RE.search(ln)
            ml = re.search(r"lm loss\s*:\s*([0-9.eE+-]+)", ln) or re.search(r"\bloss\s*:\s*([0-9.eE+-]+)", ln)
            if mi and ml:
                a30_l[int(mi.group(1))] = ml.group(1)
        loss_cmp["X1_vs_A30"] = cmp_loss(a30_l, x1["losses"])
    for r in (x1, a1, c1, a2):
        r.pop("losses", None)

    overhead = None
    if a1["times_steady_gt5"] and c1["times_steady_gt5"] and a2["times_steady_gt5"]:
        bm = (a1["times_steady_gt5"]["median"] + a2["times_steady_gt5"]["median"]) / 2.0
        bmean = (a1["times_steady_gt5"]["mean"] + a2["times_steady_gt5"]["mean"]) / 2.0
        overhead = {
            "base_med_ms": round(bm, 3), "base_mean_ms": round(bmean, 3),
            "c_med_ms": c1["times_steady_gt5"]["median"], "c_mean_ms": c1["times_steady_gt5"]["mean"],
            "med_pct": round((c1["times_steady_gt5"]["median"] - bm) / bm * 100.0, 3),
            "mean_pct": round((c1["times_steady_gt5"]["mean"] - bmean) / bmean * 100.0, 3),
            "drift_a2_vs_a1_med_pct": round((a2["times_steady_gt5"]["median"] - a1["times_steady_gt5"]["median"]) / a1["times_steady_gt5"]["median"] * 100.0, 3),
        }

    post = _worker_idle(worker_ips)
    out = {"sp_map": sp_map, "w_inst": w_inst, "x1": x1, "a1": a1, "c1": c1, "a2": a2, "loss_cmp": loss_cmp, "overhead": overhead, "post_idle": post}
    (base_dir / "xsp_summary.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("BXSP"); print(json.dumps(out)); print("EXSP")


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
        input=REMOTE_XSP.encode("utf-8"), capture_output=True, timeout=900, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BXSP\n" in so and "EXSP" in so:
        sys.stdout.write(so.split("BXSP\n", 1)[1].split("EXSP", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
