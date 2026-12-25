#!/usr/bin/env python3
"""Run V1 analyze-hccl fix/tamper check, Case V2 (dynamic+set_sampling+dual-queue), and Case V3 (negative+rank_dir)."""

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

REMOTE_V2V3 = r'''#!/usr/bin/env python3
import concurrent.futures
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

def _run(argv, timeout=180):
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or ""), (p.stderr or "")
    except Exception as exc:
        return -1, "", str(exc)

def _ssh_argv(ip, port, cmd):
    return [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", str(port),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR",
        f"root@{ip}", cmd,
    ]

def _worker_idle(worker_ips, ssh_port):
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
        av = ["python3", "-B", "-"] if idx == 0 else _ssh_argv(ip, ssh_port, "python3 -B -")
        r = subprocess.run(av, input=code, capture_output=True, text=True, timeout=25)
        so = (r.stdout or "").replace("\r", "")
        if "BC\n" in so and "EC" in so:
            return str(idx), {"ok": True, **json.loads(so.split("BC\n", 1)[1].split("EC", 1)[0].strip())}
        return str(idx), {"ok": False, "rc": r.returncode}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(worker_ips)) as ex:
        return dict(ex.map(one, list(enumerate(worker_ips))))

def _find_segments(cap_dir: Path):
    sroot = cap_dir / "segments"
    if not sroot.is_dir():
        return []
    out = []
    for ident in sorted(sroot.iterdir()):
        if not ident.is_dir():
            continue
        # Walk one or two levels (regular & protected/snapshots if nested!)
        for sd in sorted(ident.iterdir()):
            if sd.is_dir() and (sd / "segment.json").is_file():
                out.append(sd)
            elif sd.is_dir():
                for sub in sorted(sd.iterdir()):
                    if sub.is_dir() and (sub / "segment.json").is_file():
                        out.append(sub)
    return out

def _analyze_seg(seg_dir: Path, run_perfetto=False, tamper=False):
    sj = json.loads((seg_dir / "segment.json").read_text(encoding="utf-8"))
    tars = sorted(seg_dir.glob("host_*.tar"))
    sums = sorted(seg_dir.glob("host_*.node_summary.json"))
    if sj.get("layout") == "host_tar" and len(sums) < len(tars):
        for _ in range(30):
            time.sleep(0.5)
            sums = sorted(seg_dir.glob("host_*.node_summary.json"))
            if len(sums) >= len(tars):
                break
    entries = sorted(p.name for p in seg_dir.iterdir())
    loose_ranks = [n for n in entries if n.startswith("rank")]
    gens, cal_lens, pause_ms, sampled_out, dropped, bin_b, clk_b, ustar_bad = set(), set(), [], 0, 0, 0, 0, 0

    def _scan_bin(raw: bytes):
        nonlocal sampled_out, dropped
        if len(raw) >= 64 and raw[-17] == 0x84:
            dr, so = struct.unpack_from("<QQ", raw, len(raw) - 16)
            dropped += dr; sampled_out += so

    for tp in tars:
        with tarfile.open(tp, "r:") as tf:
            for m in tf.getmembers():
                if not m.isfile():
                    continue
                if (m.uid, m.gid, m.uname, m.gname) != (0, 0, "", ""):
                    ustar_bad += 1
                raw = tf.extractfile(m).read()
                if m.name.endswith(".bin"):
                    bin_b += len(raw); _scan_bin(raw)
                elif m.name.endswith("clock.json"):
                    clk_b += len(raw)
                    cj = json.loads(raw.decode("utf-8"))
                    gens.add(cj.get("generation"))
                    cals = cj.get("calibrations") or []
                    cal_lens.add(len(cals))
                    for c in cals:
                        gens.add(c.get("generation"))
                    ls = cj.get("last_segment")
                    if isinstance(ls, dict) and ls.get("pause_ms") is not None:
                        pause_ms.append(float(ls["pause_ms"]))

    if sj.get("layout") == "rank_dir":
        for rp in sorted(seg_dir.glob("rank*")):
            bp, cp = rp / "hccl_probe.global.segment.bin", rp / "clock.json"
            if bp.is_file():
                rb = bp.read_bytes(); bin_b += len(rb); _scan_bin(rb)
            if cp.is_file():
                rc = cp.read_bytes(); clk_b += len(rc)
                cj = json.loads(rc.decode("utf-8"))
                gens.add(cj.get("generation"))
                cal_lens.add(len(cj.get("calibrations") or []))
                ls = cj.get("last_segment")
                if isinstance(ls, dict) and ls.get("pause_ms") is not None:
                    pause_ms.append(float(ls["pause_ms"]))

    rc_an, out_an, err_an = _run(
        ["tilexr-straggler", "analyze-hccl", "--minimum-ns", "1000000", "--marker-noise-ns", "10000", str(seg_dir)],
        timeout=180,
    )
    an_status = ""
    m = re.search(r'"status"\s*:\s*"([^"]+)"', out_an)
    if m:
        an_status = m.group(1)

    pf = None
    if run_perfetto:
        pf_p = seg_dir.parent / f"{seg_dir.name}.perfetto.json"
        rc_pf, _, err_pf = _run(["tilexr-straggler", "export-perfetto", str(seg_dir), "--output", str(pf_p)], timeout=180)
        valid, sz, ev = False, 0, 0
        if rc_pf == 0 and pf_p.is_file():
            sz = pf_p.stat().st_size
            obj = json.loads(pf_p.read_text(encoding="utf-8"))
            valid = isinstance(obj, dict) and "traceEvents" in obj
            ev = len(obj.get("traceEvents", [])) if valid else 0
        pf = {"rc": rc_pf, "valid": valid, "size": sz, "events": ev, "err": err_pf[:120]}

    tamp = None
    if tamper and tars:
        td = seg_dir.parent / f"{seg_dir.name}_tampered"
        if td.exists(): shutil.rmtree(td)
        shutil.copytree(seg_dir, td)
        (td / tars[0].name).unlink()
        rc_t, out_t, err_t = _run(
            ["tilexr-straggler", "analyze-hccl", "--minimum-ns", "1000000", "--marker-noise-ns", "10000", str(td)],
            timeout=60,
        )
        tamp = {"deleted": tars[0].name, "rc": rc_t, "fail_closed": (rc_t != 0), "err": (err_t or out_t).strip()[:200]}
        shutil.rmtree(td, ignore_errors=True)

    return {
        "rel": f"{seg_dir.parent.name}/{seg_dir.name}",
        "layout": sj.get("layout"),
        "steps": sj.get("steps"),
        "sampling": sj.get("sampling"),
        "protected": sj.get("protected"),
        "cmd_id": sj.get("cmd_id"),
        "loose_ranks": len(loose_ranks),
        "n_tars": len(tars),
        "n_sums": len(sums),
        "ustar_bad": ustar_bad,
        "bin_bytes": bin_b,
        "clk_bytes": clk_b,
        "tar_bytes": sum(p.stat().st_size for p in tars),
        "sum_bytes": sum(p.stat().st_size for p in sums),
        "dropped": dropped,
        "sampled_out": sampled_out,
        "gens": sorted(g for g in gens if g is not None),
        "cal_lens": sorted(cal_lens),
        "pause_ms": {
            "n": len(pause_ms),
            "min": round(min(pause_ms), 3),
            "med": round(statistics.median(pause_ms), 3),
            "max": round(max(pause_ms), 3),
        } if pause_ms else None,
        "analyze_rc": rc_an,
        "analyze_status": an_status,
        "analyze_err": (err_an or "")[:180] if rc_an != 0 else "",
        "perfetto": pf,
        "tamper": tamp,
    }

def _pick_free_port(start_port):
    for p in range(start_port, start_port + 80):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("", p)); return p
            except OSError:
                continue
    raise RuntimeError("no free port")

def _slice_rt(idxs, out_path: Path):
    rt = json.loads(Path("/user/config/jobstart_hccl.json").read_bytes())
    wanted = {i * 8 + lr for i in idxs for lr in range(8)}
    rl = sorted([d for d in rt.get("rank_list", []) if int(str(d["rank_id"])) in wanted], key=lambda x: int(str(x["rank_id"])))
    new_rl = [dict(d, rank_id=str(ni)) for ni, d in enumerate(rl)]
    out_path.write_text(json.dumps({"version": rt.get("version", "2.0"), "status": rt.get("status", "completed"), "rank_list": new_rl}), encoding="utf-8")

def _run_pangu(cfg, tag, iters, extra_env, trig_plan, master_port, base_dir: Path, rt_path: Path, worker_ips, plib, run_perfetto_all=False):
    psrc = cfg["pangu_source"]
    run_dir = base_dir / tag
    log_dir = run_dir / "logs"
    cap_dir = run_dir / "capture"
    log_dir.mkdir(parents=True, exist_ok=True)
    if cap_dir.exists(): shutil.rmtree(cap_dir)
    extra_args = list(cfg["pangu_args"]) + [
        "--train-iters", str(iters), "--seed", "42", "--log-interval", "1",
        "--enable-tilexr", "--tilexr-capture-dir", str(cap_dir), "--tilexr-probe-step-every", "1",
    ]
    ascend_keys = ("LD_LIBRARY_PATH","ASCEND_HOME_PATH","ASCEND_TOOLKIT_HOME","ASCEND_OPP_PATH","ASCEND_CUSTOM_OPP_PATH","ATB_HOME_PATH","ASCEND_AICPU_PATH","TOOLCHAIN_HOME","PATH")
    ascend_exports = [f"export {k}={shlex.quote(os.environ[k])}" for k in ascend_keys if os.environ.get(k)]
    base_py = os.environ.get("PYTHONPATH", "")
    full_py = f"{psrc}:{base_py}" if base_py else psrc
    abort_evt = threading.Event()
    stop_watch = threading.Event()
    trig_events = []

    def _watch(t0_ref):
        try:
            idx = 0
            tf = cap_dir / ".trigger"
            tmp = cap_dir / ".trigger.tmp"
            while not stop_watch.is_set() and idx < len(trig_plan):
                max_it = 0
                for lp in log_dir.glob("node*.log"):
                    try: txt = lp.read_text(encoding="utf-8", errors="replace")
                    except OSError: continue
                    for m in ITER_RE.finditer(txt):
                        v = int(m.group(1))
                        if v > max_it: max_it = v
                tgt = trig_plan[idx]
                if max_it >= int(tgt["at_iter"]) and cap_dir.is_dir():
                    tmp.write_text(tgt["content"], encoding="utf-8")
                    os.replace(str(tmp), str(tf))
                    trig_events.append({"name": tgt["name"], "at_iter": int(tgt["at_iter"]), "seen_max_iter": max_it, "wall_s": round(time.monotonic() - t0_ref, 3)})
                    idx += 1
                    continue
                stop_watch.wait(0.12)
        except Exception as exc:
            trig_events.append({"error": str(exc)})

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
            *ascend_exports,
            f"cd {psrc!r}",
            *[f"unset {k} || true" for k in ENV_UNSET],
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
            f"cat <<'EOF_TXR_L' > {lpy!r}",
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
            "EOF_TXR_L",
            f"export LD_PRELOAD={plib!r}",
            *[f"export {k}={shlex.quote(str(v))}" for k, v in sorted(extra_env.items())],
            "env | grep -E '^(LD_PRELOAD|TILEXR_|IBV_|RDMAV_)' | sort > " + shlex.quote(str(log_dir / f"env{nr}.txt")) + " || true",
            f"torchrun --nnodes={len(worker_ips)} --nproc_per_node=8 --node_rank={nr} --master_addr={worker_ips[0]} --master_port={master_port} {shlex.quote(lpy)} " + " ".join(shlex.quote(str(x)) for x in extra_args) + f" >{shlex.quote(str(lf))} 2>&1",
            "exit $?",
        ]
        t0 = time.monotonic()
        av = ["bash", "-s"] if nr == 0 else _ssh_argv(ip, 2222, "bash -s")
        p = subprocess.Popen(av, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        p.stdin.write("\n".join(lines) + "\n"); p.stdin.close()
        deadline = t0 + 360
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
                if nr != 0:
                    subprocess.run(_ssh_argv(ip, 2222, f"pkill -9 -f '[l]aunch_omni_{base_dir.name}_{tag}_n{nr}' || true"), capture_output=True, timeout=10)
                break
            time.sleep(0.5)
        if rc == 0: rc = p.returncode
        if rc != 0: abort_evt.set()
        return str(nr), rc

    t0 = time.monotonic()
    wt = None
    if trig_plan:
        wt = threading.Thread(target=_watch, args=(t0,), daemon=True); wt.start()
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(worker_ips)) as ex:
        node_rcs = dict(ex.map(launch, list(enumerate(worker_ips))))
    stop_watch.set()
    if wt: wt.join(timeout=5)
    wall_s = round(time.monotonic() - t0, 2)
    all_ok = all(v == 0 for v in node_rcs.values())

    n0_txt = (log_dir / "node0.log").read_text(encoding="utf-8", errors="replace") if (log_dir / "node0.log").is_file() else ""
    segs = []
    if all_ok:
        time.sleep(2.0)
        for sd in _find_segments(cap_dir):
            segs.append(_analyze_seg(sd, run_perfetto=run_perfetto_all))

    # Extract final rank0 clock.json dynamic_events & generations
    r0_clk_p = cap_dir / "rank0/clock.json"
    r0_clk = {}
    if r0_clk_p.is_file():
        cj = json.loads(r0_clk_p.read_text(encoding="utf-8"))
        r0_clk = {
            "gen": cj.get("generation"),
            "cals": [c.get("generation") for c in (cj.get("calibrations") or [])],
            "dyn_events": cj.get("dynamic_events"),
            "last_segment": cj.get("last_segment"),
        }
    err_lines = [l.strip()[:220] for l in n0_txt.splitlines() if any(k in l for k in ("TILEXR_SAMPLE_STRIDE", "TILEXR_HCCL_PROBE_EVERY", "ValueError:", "RuntimeError:"))][-4:]
    # List all dirs under capture/segments/*
    seg_tree = {}
    sr = cap_dir / "segments"
    if sr.is_dir():
        for p in sorted(sr.iterdir()):
            if p.is_dir():
                seg_tree[p.name] = sorted(x.name for x in p.iterdir())
    return {
        "tag": tag, "all_ok": all_ok, "wall_s": wall_s, "node_rcs": node_rcs,
        "master_port": master_port, "trig_events": trig_events,
        "env0": (log_dir / "env0.txt").read_text().splitlines() if (log_dir / "env0.txt").is_file() else [],
        "r0_clock": r0_clk, "seg_tree": seg_tree, "segs": segs, "err_lines": err_lines,
    }

def main():
    cfg = json.loads(sys.argv[1])
    ws = Path(cfg["ws_root"])
    base_dir = Path(cfg["run_root"])
    base_dir.mkdir(parents=True, exist_ok=True)
    idxs = cfg["worker_indices"]
    vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
    worker_ips = []
    for i in idxs:
        if i == 0:
            o = subprocess.run(["ip", "-4", "-o", "addr", "show", "eth0"], capture_output=True, text=True).stdout
        else:
            o = subprocess.run(_ssh_argv(vc[i], 2222, "ip -4 -o addr show eth0"), capture_output=True, text=True, timeout=15).stdout
        worker_ips.append(o.split()[3].split("/")[0])

    # 1. Re-run analyze-hccl (with required flags) + real tamper test on V1 segments!
    v1_root = ws / "runs/v028-32p-v1-r1"
    v1_fix = {}
    for tag, do_tamp in (("V1a_default", True), ("C_v028_default", False)):
        sdirs = _find_segments(v1_root / tag / "capture")
        v1_fix[tag] = [_analyze_seg(sd, run_perfetto=False, tamper=(do_tamp and i == 0)) for i, sd in enumerate(sdirs)]
    # Check which exact iteration in V1a_default hit 5778ms!
    n3_txt = (v1_root / "V1a_default/logs/node3.log").read_text(encoding="utf-8", errors="replace") if (v1_root / "V1a_default/logs/node3.log").is_file() else ""
    v1a_slow_its = []
    for ln in n3_txt.splitlines():
        m1 = ITER_RE.search(ln)
        m2 = re.search(r"elapsed time per iteration \(ms\)\s*:\s*([0-9.]+)", ln)
        if m1 and m2 and float(m2.group(1)) > 500.0:
            v1a_slow_its.append([int(m1.group(1)), float(m2.group(1))])

    pre = _worker_idle(worker_ips, 2222)
    if not all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") for v in pre.values()):
        print("BV23"); print(json.dumps({"v1_fix": v1_fix, "v1a_slow_its": v1a_slow_its, "aborted": "not_idle", "pre": pre})); print("EV23"); return

    rt_sub = base_dir / "jobstart_hccl_sub.json"
    _slice_rt(idxs, rt_sub)
    _, plib, _ = _run(["tilexr-straggler", "probe-lib"], timeout=15)
    plib = plib.strip()

    # 2. Case V2: 27 steps, every=1, sync=10, seg_steps=5, seg_keep=2
    # Retains protected seg (6..10), stride=1 override seg (20..22 or 21..23), and restored stride=5 seg!
    t1 = json.dumps({"cmd_id": "v2-snap-recal-10", "actions": ["recalibrate", "dump_snapshot"]})
    t2 = json.dumps({"cmd_id": "v2-partial-samp-20", "actions": ["set_sampling"], "params": {"set_sampling": {"sample_stride": 1, "for_sampled_steps": 3}}})
    v2_res = _run_pangu(
        cfg, "V2_dyn", 27,
        {"TILEXR_DYNAMIC_SYNC_INTERVAL": "10", "TILEXR_SEGMENT_STEPS": "5", "TILEXR_SEGMENT_KEEP": "2", "PYTHONUNBUFFERED": "1"},
        [{"name": "snap_recal_10", "at_iter": 5, "content": t1}, {"name": "partial_samp_20", "at_iter": 15, "content": t2}],
        _pick_free_port(30210), base_dir, rt_sub, worker_ips, plib, run_perfetto_all=True,
    )

    # 3. Case V3a: negative fail-closed check (TILEXR_HCCL_PROBE_EVERY=4)
    v3a_res = _run_pangu(
        cfg, "V3a_neg_legacy", 3,
        {"TILEXR_HCCL_PROBE_EVERY": "4"},
        [], _pick_free_port(30240), base_dir, rt_sub, worker_ips, plib, run_perfetto_all=False,
    )

    # 4. Case V3b: rank_dir compat check (TILEXR_SEGMENT_BUNDLE_TAR=0, seg_steps=5, 10 steps)
    v3b_res = _run_pangu(
        cfg, "V3b_rankdir", 10,
        {"TILEXR_SEGMENT_BUNDLE_TAR": "0", "TILEXR_SEGMENT_STEPS": "5"},
        [], _pick_free_port(30270), base_dir, rt_sub, worker_ips, plib, run_perfetto_all=False,
    )

    post = _worker_idle(worker_ips, 2222)
    out = {"v1_fix": v1_fix, "v1a_slow_its": v1a_slow_its, "v2": v2_res, "v3a": v3a_res, "v3b": v3b_res, "post_idle": post}
    (base_dir / "summary.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("BV23")
    print(json.dumps(out))
    print("EV23")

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
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        opts = [
            "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=30",
            "-o", "LogLevel=ERROR",
        ]
        c_ssh = [ssh_bin, *opts, f"root@{args['entry_host']}"]
        py_bin = args["python_bin"]
        py_dir = str(Path(py_bin).parent).replace("\\", "/")
        r = subprocess.run(
            c_ssh + [f"export PATH={py_dir}:$PATH; {py_bin} -B - {shlex.quote(json.dumps(args['remote_cfg']))}"],
            input=REMOTE_V2V3.encode("utf-8"), capture_output=True, timeout=900, creationflags=NO_WIN,
        )
        so = r.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BV23\n" in so and "EV23" in so:
            sys.stdout.write(so.split("BV23\n", 1)[1].split("EV23", 1)[0].strip() + "\n")
        else:
            sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 240)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
