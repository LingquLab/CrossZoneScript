#!/usr/bin/env python3
"""Targeted V2_recheck_r2 for v0.2.8 (68ae412b): ensure .trigger lands cleanly before step 10 and step 20."""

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

REMOTE_V2R2 = r'''#!/usr/bin/env python3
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
    p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    return p.returncode, (p.stdout or ""), (p.stderr or "")

def _ssh_argv(ip, cmd):
    return [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR",
        f"root@{ip}", cmd,
    ]

def _worker_idle(worker_ips):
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
        av = ["python3", "-B", "-"] if idx == 0 else _ssh_argv(ip, "python3 -B -")
        r = subprocess.run(av, input=code, capture_output=True, text=True, timeout=25)
        so = (r.stdout or "").replace("\r", "")
        if "BC\n" in so and "EC" in so:
            return str(idx), {"ok": True, **json.loads(so.split("BC\n", 1)[1].split("EC", 1)[0].strip())}
        return str(idx), {"ok": False, "rc": r.returncode}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(worker_ips)) as ex:
        return dict(ex.map(one, list(enumerate(worker_ips))))

def _find_segments(cap_dir: Path):
    sroot = cap_dir / "segments"
    if not sroot.is_dir(): return []
    out = []
    for ident in sorted(sroot.iterdir()):
        if not ident.is_dir(): continue
        for sd in sorted(ident.iterdir()):
            if sd.is_dir() and (sd / "segment.json").is_file():
                out.append(sd)
    return out

def _analyze_seg(seg_dir: Path):
    sj = json.loads((seg_dir / "segment.json").read_text(encoding="utf-8"))
    tars = sorted(seg_dir.glob("host_*.tar"))
    sums = sorted(seg_dir.glob("host_*.node_summary.json"))
    for _ in range(40):
        if len(sums) >= len(tars): break
        time.sleep(0.5)
        sums = sorted(seg_dir.glob("host_*.node_summary.json"))
    gens, pause_ms, sampled_out, dropped, bin_b, ustar_bad, member_cnt = set(), [], 0, 0, 0, 0, 0
    for tp in tars:
        with tarfile.open(tp, "r:") as tf:
            for m in tf.getmembers():
                if not m.isfile(): continue
                member_cnt += 1
                if (m.uid, m.gid, m.uname, m.gname) != (0, 0, "", ""): ustar_bad += 1
                raw = tf.extractfile(m).read()
                if m.name.endswith(".bin"):
                    bin_b += len(raw)
                    if len(raw) >= 64 and raw[-17] == 0x84:
                        dr, so = struct.unpack_from("<QQ", raw, len(raw) - 16)
                        dropped += dr; sampled_out += so
                elif m.name.endswith("clock.json"):
                    cj = json.loads(raw.decode("utf-8"))
                    gens.add(cj.get("generation"))
                    for c in (cj.get("calibrations") or []): gens.add(c.get("generation"))
                    ls = cj.get("last_segment")
                    if isinstance(ls, dict) and ls.get("pause_ms") is not None:
                        pause_ms.append(float(ls["pause_ms"]))
    rc_an, out_an, err_an = _run(["tilexr-straggler", "analyze-hccl", "--minimum-ns", "1000000", "--marker-noise-ns", "10000", str(seg_dir)], timeout=180)
    m = re.search(r'"status"\s*:\s*"([^"]+)"', out_an)
    pf_p = seg_dir.parent / f"{seg_dir.name}.perfetto.json"
    rc_pf, _, _ = _run(["tilexr-straggler", "export-perfetto", str(seg_dir), "--output", str(pf_p)], timeout=180)
    valid, sz, ev = False, 0, 0
    if rc_pf == 0 and pf_p.is_file():
        sz = pf_p.stat().st_size
        obj = json.loads(pf_p.read_text(encoding="utf-8"))
        valid = isinstance(obj, dict) and "traceEvents" in obj
        ev = len(obj.get("traceEvents", [])) if valid else 0
    return {
        "seg": seg_dir.name, "layout": sj.get("layout"), "steps": sj.get("steps"),
        "sampling": sj.get("sampling"), "protected": sj.get("protected"), "cmd_id": sj.get("cmd_id"),
        "n_tars": len(tars), "n_sums": len(sums), "member_cnt": member_cnt, "ustar_bad": ustar_bad,
        "bin_bytes": bin_b, "dropped": dropped, "sampled_out": sampled_out,
        "gens": sorted(g for g in gens if g is not None),
        "pause_ms": {"n": len(pause_ms), "min": round(min(pause_ms), 3), "med": round(statistics.median(pause_ms), 3), "max": round(max(pause_ms), 3)} if pause_ms else None,
        "analyze_rc": rc_an, "analyze_status": m.group(1) if m else "",
        "perfetto": {"rc": rc_pf, "valid": valid, "size": sz, "events": ev},
    }

def main():
    rcfg = json.loads(sys.argv[1])
    ws = Path(rcfg["ws_root"])
    cfg = json.loads((ws / "runs/pangu32p-big24l-r2/cfg.json").read_text(encoding="utf-8"))
    cfg.setdefault("local_tmp_root", rcfg["local_tmp_root"])
    base_dir = Path(rcfg["run_root"])
    run_dir = base_dir / "V2_recheck_r2"
    log_dir = run_dir / "logs"
    cap_dir = run_dir / "capture"
    if run_dir.exists(): shutil.rmtree(run_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    idxs = rcfg["worker_indices"]
    vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
    worker_ips = [
        subprocess.run(["ip", "-4", "-o", "addr", "show", "eth0"], capture_output=True, text=True).stdout.split()[3].split("/")[0] if i == 0
        else subprocess.run(_ssh_argv(vc[i], "ip -4 -o addr show eth0"), capture_output=True, text=True, timeout=15).stdout.split()[3].split("/")[0]
        for i in idxs
    ]
    pre = _worker_idle(worker_ips)
    if not all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") for v in pre.values()):
        print("BV2R"); print(json.dumps({"aborted": "not_idle", "pre": pre})); print("EV2R"); return

    rt_path = base_dir / "jobstart_hccl_sub.json"
    _, plib, _ = _run(["tilexr-straggler", "probe-lib"], timeout=15)
    plib = plib.strip()
    port = 30770
    for p in range(30770, 30850):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try: s.bind(("", p)); port = p; break
            except OSError: continue

    t1 = json.dumps({"cmd_id": "v2r-snap-recal-10", "actions": ["recalibrate", "dump_snapshot"]})
    t2 = json.dumps({"cmd_id": "v2r-partial-samp-20", "actions": ["set_sampling"], "params": {"set_sampling": {"sample_stride": 1, "for_sampled_steps": 3}}})
    trig_events = []
    stop_watch = threading.Event()
    t0_ref = time.monotonic()

    def _watch():
        tf = cap_dir / ".trigger"
        tmp = cap_dir / ".trigger.tmp"
        stage = 0
        while not stop_watch.is_set() and stage < 2:
            # Stage 0: write snap_recal_10 immediately once capture/ exists (well before step 10!)
            if stage == 0 and (cap_dir / "rank0").is_dir():
                tmp.write_text(t1, encoding="utf-8")
                os.replace(str(tmp), str(tf))
                trig_events.append({"name": "snap_recal_10", "wall_s": round(time.monotonic() - t0_ref, 3), "seen_max_iter": 0})
                stage = 1
                continue
            # Stage 1: wait until step 10 consumed .trigger (or rank0 clock shows generation bumped) AND max_it >= 11
            if stage == 1:
                max_it = 0
                for lp in log_dir.glob("node*.log"):
                    try: txt = lp.read_text(encoding="utf-8", errors="replace")
                    except OSError: continue
                    for m in ITER_RE.finditer(txt):
                        v = int(m.group(1))
                        if v > max_it: max_it = v
                if ((not tf.exists()) and max_it >= 11) or max_it >= 13:
                    tmp.write_text(t2, encoding="utf-8")
                    os.replace(str(tmp), str(tf))
                    trig_events.append({"name": "partial_samp_20", "wall_s": round(time.monotonic() - t0_ref, 3), "seen_max_iter": max_it})
                    stage = 2
                    continue
            stop_watch.wait(0.1)

    psrc = cfg["pangu_source"]
    extra_args = list(cfg["pangu_args"]) + [
        "--train-iters", "27", "--seed", "42", "--log-interval", "1",
        "--enable-tilexr", "--tilexr-capture-dir", str(cap_dir), "--tilexr-probe-step-every", "1",
    ]
    ascend_keys = ("LD_LIBRARY_PATH","ASCEND_HOME_PATH","ASCEND_TOOLKIT_HOME","ASCEND_OPP_PATH","ASCEND_CUSTOM_OPP_PATH","ATB_HOME_PATH","ASCEND_AICPU_PATH","TOOLCHAIN_HOME","PATH")
    ascend_exports = [f"export {k}={shlex.quote(os.environ[k])}" for k in ascend_keys if os.environ.get(k)]
    base_py = os.environ.get("PYTHONPATH", "")
    full_py = f"{psrc}:{base_py}" if base_py else psrc
    abort_evt = threading.Event()

    def launch(it):
        nr, ip = it
        lf = log_dir / f"node{nr}.log"
        lt = cfg["local_tmp_root"]
        plog = f"{lt}/plog/{base_dir.name}_V2r2/n{nr}"
        pyc = f"{lt}/pycache/{base_dir.name}_V2r2/n{nr}"
        lpy = f"{lt}/launch_omni_{base_dir.name}_V2r2_n{nr}.py"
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
            "export TILEXR_DYNAMIC_SYNC_INTERVAL=10",
            "export TILEXR_SEGMENT_STEPS=5",
            "export TILEXR_SEGMENT_KEEP=2",
            "export PYTHONUNBUFFERED=1",
            f"torchrun --nnodes={len(worker_ips)} --nproc_per_node=8 --node_rank={nr} --master_addr={worker_ips[0]} --master_port={port} {shlex.quote(lpy)} " + " ".join(shlex.quote(str(x)) for x in extra_args) + f" >{shlex.quote(str(lf))} 2>&1",
            "exit $?",
        ]
        av = ["bash", "-s"] if nr == 0 else _ssh_argv(ip, "bash -s")
        p = subprocess.Popen(av, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        p.stdin.write("\n".join(lines) + "\n"); p.stdin.close()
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
                break
            time.sleep(0.5)
        if rc == 0: rc = p.returncode
        if rc != 0: abort_evt.set()
        return str(nr), rc

    wt = threading.Thread(target=_watch, daemon=True); wt.start()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        node_rcs = dict(ex.map(launch, list(enumerate(worker_ips))))
    stop_watch.set(); wt.join(timeout=5)
    wall_s = round(time.monotonic() - t0_ref, 2)
    all_ok = all(v == 0 for v in node_rcs.values())
    time.sleep(2.0)
    segs = [_analyze_seg(sd) for sd in _find_segments(cap_dir)] if all_ok else []
    r0_clk = {}
    if (cap_dir / "rank0/clock.json").is_file():
        cj = json.loads((cap_dir / "rank0/clock.json").read_text(encoding="utf-8"))
        r0_clk = {"gen": cj.get("generation"), "cals": [c.get("generation") for c in (cj.get("calibrations") or [])], "dyn_events": cj.get("dynamic_events"), "last_segment": cj.get("last_segment")}
    slow_its = []
    if (log_dir / "node3.log").is_file():
        for ln in (log_dir / "node3.log").read_text(encoding="utf-8", errors="replace").splitlines():
            m1 = ITER_RE.search(ln); m2 = re.search(r"elapsed time per iteration \(ms\)\s*:\s*([0-9.]+)", ln)
            if m1 and m2 and float(m2.group(1)) >= 600.0:
                slow_its.append([int(m1.group(1)), round(float(m2.group(1)), 1)])
    post = _worker_idle(worker_ips)
    out = {"all_ok": all_ok, "wall_s": wall_s, "node_rcs": node_rcs, "port": port, "trig_events": trig_events, "slow_its_ge600": slow_its, "r0_clock": r0_clk, "segs": segs, "post_idle": post}
    (run_dir / "summary.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("BV2R"); print(json.dumps(out)); print("EV2R")

if __name__ == "__main__":
    main()
'''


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
        py_bin = args["python_bin"]
        py_dir = str(Path(py_bin).parent).replace("\\", "/")
        r = subprocess.run(
            [ssh_bin, *opts, f"root@{args['entry_host']}", f"export PATH={py_dir}:$PATH; {py_bin} -B - {shlex.quote(json.dumps(args['remote_cfg']))}"],
            input=REMOTE_V2R2.encode("utf-8"), capture_output=True, timeout=600, creationflags=NO_WIN,
        )
        so = r.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BV2R\n" in so and "EV2R" in so:
            sys.stdout.write(so.split("BV2R\n", 1)[1].split("EV2R", 1)[0].strip() + "\n")
        else:
            sys.stdout.write(json.dumps({"rc": r.returncode, "err": CTRL_RE.sub("?", r.stderr.decode("utf-8", "replace")[-300:])}) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"err": str(exc)[:200]}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
