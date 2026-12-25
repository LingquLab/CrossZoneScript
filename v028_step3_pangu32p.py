#!/usr/bin/env python3
"""Generic v0.2.8 PanGu 32P acceptance driver (Cases V1, V2, V3) with zero-env defaults & tar audits."""

from __future__ import annotations

import argparse
import base64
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

REMOTE_DRIVER = r'''#!/usr/bin/env python3
import concurrent.futures
import io
import json
import os
import re
import shlex
import shutil
import signal
import socket
import statistics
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


def _run(argv, timeout=60, env=None, cwd=None):
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=env, cwd=cwd)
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


def _worker_idle_and_procs(worker_ips, ssh_port):
    code = (
        "import json, os, subprocess\n"
        "smi = subprocess.run(['npu-smi','info'], capture_output=True, text=True, timeout=10).stdout\n"
        "idle = sum(1 for ln in smi.splitlines() if 'No running processes found in NPU' in ln)\n"
        "me = os.getpid()\n"
        "leftover = []\n"
        "for pid in os.listdir('/proc'):\n"
        "    if not pid.isdigit() or int(pid) == me: continue\n"
        "    try: cmd = open(f'/proc/{pid}/cmdline','rb').read().replace(b'\\x00',b' ').decode('utf-8','replace').strip()\n"
        "    except OSError: continue\n"
        "    if any(k in cmd for k in ('pretrain_omni','torchrun','launch_omni_')):\n"
        "        leftover.append(int(pid))\n"
        "print('BC'); print(json.dumps({'host': os.uname().nodename.split('.')[0], 'idle': idle, 'leftover': leftover})); print('EC')\n"
    )
    def one(item):
        idx, ip = item
        argv = ["python3", "-B", "-"] if idx == 0 else _ssh_argv(ip, ssh_port, "python3 -B -")
        try:
            p = subprocess.run(argv, input=code, capture_output=True, text=True, timeout=25)
            so = (p.stdout or "").replace("\r", "")
            if "BC\n" in so and "EC" in so:
                return str(idx), {"ok": True, **json.loads(so.split("BC\n", 1)[1].split("EC", 1)[0].strip())}
            return str(idx), {"ok": False, "rc": p.returncode}
        except Exception as exc:
            return str(idx), {"ok": False, "err": str(exc)[:100]}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(worker_ips)) as ex:
        return dict(ex.map(one, list(enumerate(worker_ips))))


def _slice_ranktable(idxs, out_path: Path):
    rt = json.loads(Path("/user/config/jobstart_hccl.json").read_bytes())
    wanted = set()
    for i in idxs:
        for lr in range(8):
            wanted.add(i * 8 + lr)
    rl = [d for d in rt.get("rank_list", []) if int(str(d["rank_id"])) in wanted]
    # Preserve exact original local_id/level_list/server_ip, re-index rank_id 0..len-1
    rank_map = {int(str(d["rank_id"])): ni for ni, d in enumerate(sorted(rl, key=lambda x: int(str(x["rank_id"]))))}
    new_rl = []
    for d in sorted(rl, key=lambda x: int(str(x["rank_id"]))):
        nd = dict(d)
        nd["rank_id"] = str(rank_map[int(str(d["rank_id"]))])
        new_rl.append(nd)
    sub = {"version": rt.get("version", "2.0"), "status": rt.get("status", "completed"), "rank_list": new_rl}
    out_path.write_text(json.dumps(sub), encoding="utf-8")
    return len(new_rl)


def _pick_free_port(start_port):
    for p in range(start_port, start_port + 80):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("", p))
                return p
            except OSError:
                continue
    raise RuntimeError(f"no free port near {start_port}")


def _parse_pangu_losses(log_path: Path):
    losses = {}
    times_ms = []
    text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
    for line in text.splitlines():
        m_it = ITER_RE.search(line)
        if not m_it:
            continue
        it = int(m_it.group(1))
        m_loss = re.search(r"lm loss\s*:\s*([0-9.eE+-]+)", line) or re.search(r"\bloss\s*:\s*([0-9.eE+-]+)", line)
        if m_loss:
            losses[it] = m_loss.group(1)
        m_t = re.search(r"elapsed time per iteration \(ms\)\s*:\s*([0-9.eE+-]+)", line)
        if m_t:
            times_ms.append((it, float(m_t.group(1))))
    return {"losses": losses, "times_ms": times_ms, "tail": text[-800:]}


def _tstats(pairs, min_it=0):
    vals = [t for it, t in pairs if it > min_it]
    if not vals:
        return None
    s = sorted(vals)
    return {
        "n": len(s),
        "mean": round(sum(s) / len(s), 3),
        "median": round(statistics.median(s), 3),
        "min": round(s[0], 3),
        "max": round(s[-1], 3),
        "stdev": round(statistics.stdev(s), 3) if len(s) > 1 else 0.0,
    }


def _sym_overhead(c_pairs, a1_pairs, a2_pairs, min_it=5):
    cs = _tstats(c_pairs, min_it)
    s1 = _tstats(a1_pairs, min_it)
    s2 = _tstats(a2_pairs, min_it)
    if not (cs and s1 and s2):
        return None
    bm = 0.5 * (s1["mean"] + s2["mean"])
    bmed = 0.5 * (s1["median"] + s2["median"])
    return {
        "mean_pct": round(100.0 * (cs["mean"] - bm) / bm, 4),
        "delta_mean_ms": round(cs["mean"] - bm, 3),
        "median_pct": round(100.0 * (cs["median"] - bmed) / bmed, 4),
        "delta_median_ms": round(cs["median"] - bmed, 3),
        "c": cs, "a1": s1, "a2": s2,
    }


def _loss_cmp(base, cur):
    keys = sorted(set(base) & set(cur))
    mm = [k for k in keys if base[k] != cur[k]]
    return {"compared": len(keys), "mismatch": len(mm), "bad_head": mm[:5]}


def _audit_segment(seg_dir: Path, run_perfetto=True, tamper_test=False, py_exe="python3"):
    sj_p = seg_dir / "segment.json"
    if not sj_p.is_file():
        return {"dir": seg_dir.name, "error": "missing_segment_json"}
    sj = json.loads(sj_p.read_text(encoding="utf-8"))
    entries = sorted(p.name for p in seg_dir.iterdir())
    loose_ranks = [n for n in entries if n.startswith("rank")]
    tars = sorted(seg_dir.glob("host_*.tar"))
    sums = sorted(seg_dir.glob("host_*.node_summary.json"))

    # Inspect tar headers, internal bin/clock bytes, generations, pause_ms, sampled_out
    ustar_bad = 0
    tar_member_count = 0
    bin_bytes = 0
    clk_bytes = 0
    tar_bytes = sum(p.stat().st_size for p in tars)
    sum_bytes = sum(p.stat().st_size for p in sums)
    gens = set()
    pause_ms = []
    sampled_outs = 0
    dropped = 0
    cal_lens = set()

    # Load official compact reader from installed package
    import tilexr_straggler.hccl_probe_compact as hpc
    def _scan_bin(raw: bytes):
        nonlocal sampled_outs, dropped
        if len(raw) < 64:
            return
        # Walk v3 header + trailer 0x84
        if raw[-17] == 0x84:
            import struct
            dr, so = struct.unpack_from("<QQ", raw, len(raw) - 16)
            dropped += dr
            sampled_outs += so

    for tp in tars:
        with tarfile.open(tp, "r:") as tf:
            for m in tf.getmembers():
                if not m.isfile():
                    continue
                tar_member_count += 1
                if (m.uid, m.gid, m.uname, m.gname) != (0, 0, "", ""):
                    ustar_bad += 1
                raw = tf.extractfile(m).read()
                if m.name.endswith(".bin"):
                    bin_bytes += len(raw)
                    _scan_bin(raw)
                elif m.name.endswith("clock.json"):
                    clk_bytes += len(raw)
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
            bp = rp / "hccl_probe.global.segment.bin"
            cp = rp / "clock.json"
            if bp.is_file():
                rb = bp.read_bytes()
                bin_bytes += len(rb)
                _scan_bin(rb)
            if cp.is_file():
                rc = cp.read_bytes()
                clk_bytes += len(rc)
                cj = json.loads(rc.decode("utf-8"))
                gens.add(cj.get("generation"))
                cals = cj.get("calibrations") or []
                cal_lens.add(len(cals))
                ls = cj.get("last_segment")
                if isinstance(ls, dict) and ls.get("pause_ms") is not None:
                    pause_ms.append(float(ls["pause_ms"]))

    # Wait briefly if async node_summary.json still flushing
    if sj.get("layout") == "host_tar" and len(sums) < len(tars):
        for _ in range(30):
            time.sleep(0.5)
            sums = sorted(seg_dir.glob("host_*.node_summary.json"))
            if len(sums) >= len(tars):
                break
        sum_bytes = sum(p.stat().st_size for p in sums)

    ns_ok = True
    ns_schemas = set()
    ns_lanes_minmax = []
    ns_slow_minmax = []
    for sp in sums:
        obj = json.loads(sp.read_text(encoding="utf-8"))
        ns_schemas.add(obj.get("schema"))
        lanes = obj.get("lanes") or []
        slow = obj.get("top_slowest") or []
        ns_lanes_minmax.append(len(lanes))
        ns_slow_minmax.append(len(slow))
        if obj.get("schema") != "tilexr_node_summary.v1" or not lanes or not slow:
            ns_ok = False

    # CLI analyze-hccl directly on segment dir
    rc_an, out_an, err_an = _run(["tilexr-straggler", "analyze-hccl", str(seg_dir)], timeout=180)
    an_status = ""
    if '"status": "complete"' in out_an or '"status":"complete"' in out_an:
        an_status = "complete"
    elif '"status"' in out_an:
        m = re.search(r'"status"\s*:\s*"([^"]+)"', out_an)
        an_status = m.group(1) if m else "other"

    pf = {"skipped": True}
    if run_perfetto:
        pf_p = seg_dir.parent / f"{seg_dir.name}.perfetto.json"
        rc_pf, _, err_pf = _run(["tilexr-straggler", "export-perfetto", str(seg_dir), "--output", str(pf_p)], timeout=180)
        valid = False
        sz = 0
        ev = 0
        if rc_pf == 0 and pf_p.is_file():
            sz = pf_p.stat().st_size
            obj = json.loads(pf_p.read_text(encoding="utf-8"))
            valid = isinstance(obj, dict) and "traceEvents" in obj
            ev = len(obj.get("traceEvents", [])) if valid else 0
        pf = {"rc": rc_pf, "valid": valid, "size": sz, "events": ev, "err": err_pf[:160]}

    tamper = None
    if tamper_test and tars:
        td = seg_dir.parent / f"{seg_dir.name}_tampered"
        if td.exists():
            shutil.rmtree(td)
        shutil.copytree(seg_dir, td)
        (td / tars[0].name).unlink()
        rc_t, out_t, err_t = _run(["tilexr-straggler", "analyze-hccl", str(td)], timeout=60)
        tamper = {"deleted": tars[0].name, "rc": rc_t, "fail_closed": (rc_t != 0), "err": (err_t or out_t)[:180]}
        shutil.rmtree(td, ignore_errors=True)

    return {
        "name": seg_dir.name,
        "layout": sj.get("layout"),
        "steps": sj.get("steps"),
        "step_count": len(sj.get("steps") or []),
        "sampling": sj.get("sampling"),
        "protected": sj.get("protected"),
        "cmd_id": sj.get("cmd_id"),
        "loose_ranks": loose_ranks,
        "n_tars": len(tars),
        "n_summaries": len(sums),
        "tar_members": tar_member_count,
        "ustar_bad": ustar_bad,
        "bin_bytes": bin_bytes,
        "clk_bytes": clk_bytes,
        "tar_bytes": tar_bytes,
        "sum_bytes": sum_bytes,
        "sj_probe_bytes": sj.get("probe_bytes"),
        "sj_tar_bytes": sj.get("tar_bytes"),
        "dropped": dropped,
        "sampled_out": sampled_outs,
        "gens": sorted(g for g in gens if g is not None),
        "cal_lens": sorted(cal_lens),
        "pause_ms": {
            "n": len(pause_ms),
            "min": round(min(pause_ms), 3),
            "median": round(statistics.median(pause_ms), 3),
            "max": round(max(pause_ms), 3),
        } if pause_ms else None,
        "node_summary_ok": ns_ok,
        "ns_schemas": sorted(str(x) for x in ns_schemas),
        "ns_lanes_minmax": [min(ns_lanes_minmax), max(ns_lanes_minmax)] if ns_lanes_minmax else None,
        "ns_slow_minmax": [min(ns_slow_minmax), max(ns_slow_minmax)] if ns_slow_minmax else None,
        "analyze_rc": rc_an,
        "analyze_status": an_status,
        "analyze_err": err_an[:180] if rc_an != 0 else "",
        "perfetto": pf,
        "tamper": tamper,
    }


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


def _run_round(cfg, spec, master_port, base_dir: Path):
    tag = spec["tag"]
    enable_tilexr = bool(spec["enable_tilexr"])
    train_iters = int(spec["iters"])
    step_every = int(spec.get("step_every", 10))
    extra_env = dict(spec.get("extra_env") or {})
    trig_plan = list(spec.get("trigger_plan") or [])
    audit_segs = bool(spec.get("audit_segs", enable_tilexr))
    perfetto_all = bool(spec.get("perfetto_all", False))
    perfetto_first = bool(spec.get("perfetto_first", False))
    tamper_first = bool(spec.get("tamper_first", False))

    worker_ips = cfg["worker_ips"]
    ssh_port = cfg["worker_ssh_port"]
    psrc = cfg["pangu_source"]
    rt_path = cfg["rank_table_32p"]
    master_addr = worker_ips[0]
    run_dir = base_dir / tag
    log_dir = run_dir / "logs"
    cap_dir = run_dir / "capture"
    log_dir.mkdir(parents=True, exist_ok=True)
    if enable_tilexr and cap_dir.exists():
        shutil.rmtree(cap_dir)

    _, plib, _ = _run(["tilexr-straggler", "probe-lib"], timeout=15)
    plib = plib.strip()

    extra_args = list(cfg["pangu_args"]) + ["--train-iters", str(train_iters), "--seed", "42", "--log-interval", "1"]
    if enable_tilexr:
        extra_args += ["--enable-tilexr", "--tilexr-capture-dir", str(cap_dir), "--tilexr-probe-step-every", str(step_every)]
    else:
        extra_args += ["--disable-tilexr"]

    ascend_keys = (
        "LD_LIBRARY_PATH", "ASCEND_HOME_PATH", "ASCEND_TOOLKIT_HOME",
        "ASCEND_OPP_PATH", "ASCEND_CUSTOM_OPP_PATH", "ATB_HOME_PATH",
        "ASCEND_AICPU_PATH", "TOOLCHAIN_HOME", "PATH",
    )
    ascend_exports = [f"export {k}={shlex.quote(os.environ[k])}" for k in ascend_keys if os.environ.get(k)]
    base_pypath = os.environ.get("PYTHONPATH", "")
    full_pypath = f"{psrc}:{base_pypath}" if base_pypath else f"{psrc}"

    abort_evt = threading.Event()
    stop_watch = threading.Event()
    trig_events = []

    def _watch_and_trigger(t0_ref):
        try:
            idx = 0
            trig_file = cap_dir / ".trigger"
            tmp_file = cap_dir / ".trigger.tmp"
            while not stop_watch.is_set() and idx < len(trig_plan):
                max_it = 0
                for lp in log_dir.glob("node*.log"):
                    try:
                        txt = lp.read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        continue
                    for m in ITER_RE.finditer(txt):
                        v = int(m.group(1))
                        if v > max_it:
                            max_it = v
                target = trig_plan[idx]
                if max_it >= int(target["at_iter"]) and cap_dir.is_dir():
                    raw = target["content"]
                    tmp_file.write_text(raw, encoding="utf-8")
                    os.replace(str(tmp_file), str(trig_file))
                    trig_events.append({
                        "name": target["name"], "at_iter": int(target["at_iter"]),
                        "seen_max_iter": max_it, "wall_s": round(time.monotonic() - t0_ref, 3),
                    })
                    idx += 1
                    continue
                stop_watch.wait(0.12)
        except Exception as exc:
            trig_events.append({"error": f"{type(exc).__name__}:{exc}"})

    def launch_one(item):
        node_rank, ip = item
        log_file = log_dir / f"node{node_rank}.log"
        local_tmp = cfg["local_tmp_root"]
        plog_dir = f"{local_tmp}/plog/{base_dir.name}_{tag}/n{node_rank}"
        pycache_dir = f"{local_tmp}/pycache/{base_dir.name}_{tag}/n{node_rank}"
        launch_py = f"{local_tmp}/launch_omni_{base_dir.name}_{tag}_n{node_rank}.py"
        unset_keys = list(ENV_UNSET)
        if not enable_tilexr:
            unset_keys.append("LD_PRELOAD")
        shell_lines = [
            "set -uo pipefail",
            f"mkdir -p {plog_dir!r} {pycache_dir!r} {str(log_dir)!r}",
            "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || true",
            *ascend_exports,
            f"cd {psrc!r}",
            *[f"unset {k} || true" for k in unset_keys],
            f"export PYTHONPATH={full_pypath!r}:\"${{PYTHONPATH:-}}\"",
            f"export PYTHONPYCACHEPREFIX={pycache_dir!r}",
            f"export ASCEND_PROCESS_LOG_PATH={plog_dir!r}",
            f"export RANK_TABLE_FILE={rt_path!r}",
            "export HCCL_DETERMINISTIC=true",
            "export TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1",
            "export HCCL_WHITELIST_DISABLE=1",
            "export GLOO_SOCKET_IFNAME=eth0",
            "export HCCL_SOCKET_IFNAME=eth0",
            "export CUDA_DEVICE_MAX_CONNECTIONS=1",
            f"cat <<'EOF_TXR_L' > {launch_py!r}",
            "import runpy, sys",
            "import cann_ops_nn  # noqa: F401",
            "import torch, torch_npu  # noqa: F401",
            "assert hasattr(torch.ops.cann_ops_nn, 'swiglu_group'), 'cann_ops_nn.swiglu_group missing'",
            "_orig_gdc = torch.cuda.get_device_capability",
            "torch.cuda.get_device_capability = lambda device=None: ((0, 0) if _orig_gdc(device) is None else _orig_gdc(device))",
            "if hasattr(torch, 'npu') and hasattr(torch.npu, 'get_device_capability'):",
            "    _orig_ngdc = torch.npu.get_device_capability",
            "    torch.npu.get_device_capability = lambda device=None: ((0, 0) if _orig_ngdc(device) is None else _orig_ngdc(device))",
            "from PanGu.data_pipeline.tokenizer import tokenizer as _txr_tok",
            "if hasattr(_txr_tok, '_NullTokenizer'):",
            "    _NT = _txr_tok._NullTokenizer",
            "    if not hasattr(_NT, 'unique_identifiers'):",
            "        _NT.unique_identifiers = property(lambda self: {'class': 'NullTokenizer', 'vocab_size': self.vocab_size})",
            "    if not hasattr(_NT, 'pad'): _NT.pad = property(lambda self: self._eos_id)",
            "    if not hasattr(_NT, 'eos'): _NT.eos = property(lambda self: self._eos_id)",
            "if hasattr(_txr_tok, 'TokenizerAdaptor'):",
            "    _TA = _txr_tok.TokenizerAdaptor",
            "    if not hasattr(_TA, 'pad'): _TA.pad = property(lambda self: getattr(self.tokenizer, 'pad', self.eod))",
            "    if not hasattr(_TA, 'eos'): _TA.eos = property(lambda self: getattr(self.tokenizer, 'eos', self.eod))",
            "sys.argv = ['PanGu.entrypoints.pretrain_omni'] + sys.argv[1:]",
            "runpy.run_module('PanGu.entrypoints.pretrain_omni', run_name='__main__')",
            "EOF_TXR_L",
        ]
        if enable_tilexr:
            shell_lines.append(f"export LD_PRELOAD={plib!r}")
            for ek, ev in sorted(extra_env.items()):
                shell_lines.append(f"export {ek}={shlex.quote(str(ev))}")
        shell_lines.append(
            "env | grep -E '^(LD_PRELOAD|TILEXR_|IBV_|RDMAV_|PANGU_TILEXR_)' | sort > "
            + shlex.quote(str(log_dir / f"env{node_rank}.txt")) + " || true"
        )
        arg_str = " ".join(shlex.quote(str(x)) for x in extra_args)
        shell_lines.append(
            f"torchrun --nnodes={len(worker_ips)} --nproc_per_node=8 "
            f"--node_rank={node_rank} --master_addr={master_addr} --master_port={master_port} "
            f"{shlex.quote(launch_py)} {arg_str} >{shlex.quote(str(log_file))} 2>&1"
        )
        shell_lines.append("exit $?")
        script = "\n".join(shell_lines) + "\n"
        t0 = time.monotonic()
        argv = ["bash", "-s"] if node_rank == 0 else _ssh_argv(ip, ssh_port, "bash -s")
        proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        proc.stdin.write(script)
        proc.stdin.close()
        deadline = t0 + cfg.get("round_timeout", 420)
        rc = 0
        while proc.poll() is None:
            if abort_evt.is_set() or time.monotonic() > deadline:
                rc = 124 if time.monotonic() > deadline else 125
                try: os.killpg(proc.pid, signal.SIGTERM)
                except OSError: pass
                time.sleep(1.5)
                if proc.poll() is None:
                    try: os.killpg(proc.pid, signal.SIGKILL)
                    except OSError: pass
                if node_rank != 0:
                    subprocess.run(_ssh_argv(ip, ssh_port, f"pkill -9 -f '[l]aunch_omni_{base_dir.name}_{tag}_n{node_rank}' || true"), capture_output=True, timeout=10)
                break
            time.sleep(0.5)
        if rc == 0:
            rc = proc.returncode
        if rc != 0:
            abort_evt.set()
        return str(node_rank), rc

    t_start = time.monotonic()
    wt = None
    if trig_plan:
        wt = threading.Thread(target=_watch_and_trigger, args=(t_start,), daemon=True)
        wt.start()
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(worker_ips)) as ex:
        node_rcs = dict(ex.map(launch_one, list(enumerate(worker_ips))))
    stop_watch.set()
    if wt:
        wt.join(timeout=5)
    wall_s = round(time.monotonic() - t_start, 2)
    all_ok = all(v == 0 for v in node_rcs.values())

    # Parse logs from node3 (last PP stage prints loss) or fallback
    loss_file = log_dir / f"node{len(worker_ips)-1}.log"
    parsed = _parse_pangu_losses(loss_file)
    if not parsed["losses"]:
        for lp in sorted(log_dir.glob("node*.log")):
            p2 = _parse_pangu_losses(lp)
            if p2["losses"]:
                parsed = p2
                break
    env0 = (log_dir / "env0.txt").read_text(encoding="utf-8", errors="replace").splitlines() if (log_dir / "env0.txt").is_file() else []

    segs_audit = []
    if audit_segs and all_ok:
        # Give async node_summary writer a tiny settle moment
        time.sleep(2.0)
        sdirs = _find_segments(cap_dir)
        for i, sd in enumerate(sdirs):
            segs_audit.append(_audit_segment(
                sd,
                run_perfetto=(perfetto_all or (perfetto_first and i == 0)),
                tamper_test=(tamper_first and i == 0),
            ))

    # Also record dynamic warnings / error snippets in node0.log
    n0_txt = (log_dir / "node0.log").read_text(encoding="utf-8", errors="replace") if (log_dir / "node0.log").is_file() else ""
    fail_tail = ""
    if not all_ok:
        m_err = [l.strip() for l in n0_txt.splitlines() if any(k in l for k in ("TILEXR_SAMPLE_STRIDE", "TILEXR_HCCL_PROBE_EVERY", "ValueError", "RuntimeError", "Error"))][-6:]
        fail_tail = " | ".join(m_err)[:500] or n0_txt[-500:]

    return {
        "tag": tag, "enable_tilexr": enable_tilexr, "iters": train_iters, "step_every": step_every,
        "master_port": master_port, "all_ok": all_ok, "wall_s": wall_s, "node_rcs": node_rcs,
        "env0": env0, "trig_events": trig_events,
        "loss_count": len(parsed["losses"]),
        "times_all": _tstats(parsed["times_ms"], 0),
        "times_steady_gt5": _tstats(parsed["times_ms"], 5),
        "segs_count": len(segs_audit),
        "segs": segs_audit,
        "fail_tail": fail_tail,
        "_losses": parsed["losses"],
        "_times": parsed["times_ms"],
    }


def main():
    cfg = json.loads(sys.argv[1])
    mode = cfg["mode"]
    base_dir = Path(cfg["run_root"])
    base_dir.mkdir(parents=True, exist_ok=True)
    idxs = cfg["worker_indices"]
    vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
    worker_hosts = [vc[i] for i in idxs]
    # Resolve eth0 IPs for master_addr & SSH
    worker_ips = []
    for i, h in zip(idxs, worker_hosts):
        if i == 0:
            o = subprocess.run(["ip", "-4", "-o", "addr", "show", "eth0"], capture_output=True, text=True).stdout
            worker_ips.append(o.split()[3].split("/")[0])
        else:
            o = subprocess.run(_ssh_argv(h, 2222, "ip -4 -o addr show eth0"), capture_output=True, text=True, timeout=15).stdout
            worker_ips.append(o.split()[3].split("/")[0])
    cfg["worker_ips"] = worker_ips
    cfg["worker_ssh_port"] = 2222
    rt_sub = base_dir / "jobstart_hccl_sub.json"
    rank_n = _slice_ranktable(idxs, rt_sub)
    cfg["rank_table_32p"] = str(rt_sub)

    pre = _worker_idle_and_procs(worker_ips, 2222)
    if not all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") for v in pre.values()):
        print("BRUN"); print(json.dumps({"aborted": "not_idle", "pre": pre})); print("ERUN"); return

    # Read reference v0.2.7 D1 bytes/step on SFS if present
    v027_d1_p = Path(cfg["ws_root"]) / "runs/p2a-027-d1d2-r1/D1/capture"
    v027_d1_bytes = sum(p.stat().st_size for p in v027_d1_p.glob("rank*/hccl_probe.*.bin")) if v027_d1_p.is_dir() else 0

    out = {"mode": mode, "run_root": str(base_dir), "rank_count": rank_n, "worker_indices": idxs, "pre_ok": True, "v027_d1_60step_bytes": v027_d1_bytes, "rounds": []}
    bp = int(cfg.get("base_port", 30110))

    if mode == "v1":
        specs = [
            {"tag": "A30_base", "enable_tilexr": False, "iters": 30, "step_every": 1},
            {"tag": "V1a_default", "enable_tilexr": True, "iters": 30, "step_every": 1, "audit_segs": True, "perfetto_first": True, "tamper_first": True},
            {"tag": "A1", "enable_tilexr": False, "iters": 60, "step_every": 10},
            {"tag": "C_v028_default", "enable_tilexr": True, "iters": 60, "step_every": 10, "audit_segs": True, "perfetto_first": True},
            {"tag": "A2", "enable_tilexr": False, "iters": 60, "step_every": 10},
        ]
    elif mode == "v2":
        t1 = json.dumps({"cmd_id": "v2-snap-recal-10", "actions": ["recalibrate", "dump_snapshot"]})
        t2 = json.dumps({"cmd_id": "v2-partial-samp-20", "actions": ["set_sampling"], "params": {"set_sampling": {"sample_stride": 1, "for_sampled_steps": 3}}})
        specs = [
            {
                "tag": "V2_dyn", "enable_tilexr": True, "iters": 35, "step_every": 1,
                "extra_env": {
                    "TILEXR_DYNAMIC_SYNC_INTERVAL": "10",
                    "TILEXR_SEGMENT_STEPS": "5",
                    "TILEXR_SEGMENT_KEEP": "2",
                    "PYTHONUNBUFFERED": "1",
                },
                "trigger_plan": [
                    {"name": "snap_recal_10", "at_iter": 5, "content": t1},
                    {"name": "partial_samp_20", "at_iter": 15, "content": t2},
                ],
                "audit_segs": True, "perfetto_all": True,
            },
        ]
    elif mode == "v3":
        specs = [
            {"tag": "V3a_neg_legacy", "enable_tilexr": True, "iters": 5, "step_every": 1, "extra_env": {"TILEXR_HCCL_PROBE_EVERY": "4"}, "audit_segs": False},
            {"tag": "V3b_rankdir", "enable_tilexr": True, "iters": 10, "step_every": 1, "extra_env": {"TILEXR_SEGMENT_BUNDLE_TAR": "0", "TILEXR_SEGMENT_STEPS": "5"}, "audit_segs": True},
        ]
    else:
        raise ValueError(f"unknown mode {mode}")

    by_tag = {}
    for k, sp in enumerate(specs):
        mp = _pick_free_port(bp + k * 7)
        rr = _run_round(cfg, sp, mp, base_dir)
        by_tag[sp["tag"]] = rr
        pub = {kk: vv for kk, vv in rr.items() if not kk.startswith("_")}
        out["rounds"].append(pub)
        if not rr["all_ok"] and sp["tag"] != "V3a_neg_legacy":
            out["aborted"] = f"round_{sp['tag']}_failed"
            break

    if mode == "v1" and "A30_base" in by_tag and "V1a_default" in by_tag:
        out["loss_v1a"] = _loss_cmp(by_tag["A30_base"]["_losses"], by_tag["V1a_default"]["_losses"])
    if mode == "v1" and all(t in by_tag for t in ("A1", "C_v028_default", "A2")):
        out["loss_v1b"] = _loss_cmp(by_tag["A1"]["_losses"], by_tag["C_v028_default"]["_losses"])
        out["loss_a2"] = _loss_cmp(by_tag["A1"]["_losses"], by_tag["A2"]["_losses"])
        out["overhead_v1b_steady"] = _sym_overhead(by_tag["C_v028_default"]["_times"], by_tag["A1"]["_times"], by_tag["A2"]["_times"], 5)
        out["overhead_v1b_all"] = _sym_overhead(by_tag["C_v028_default"]["_times"], by_tag["A1"]["_times"], by_tag["A2"]["_times"], 0)
        # Also dump dynamic_control set_sampling validator snippet for V2 verification
        import tilexr_straggler.dynamic_control as _dc
        dt = Path(_dc.__file__).read_text(encoding="utf-8", errors="replace")
        i_s = dt.find("def _validate_set_sampling")
        if i_s < 0: i_s = dt.find("def apply(")
        if i_s >= 0:
            out["dc_set_samp_check"] = dt[i_s:i_s + 1400]

    # Also compare V2 vs A30_base? (Skip if separate run_root; check V2 segment list directly)
    out["post_idle"] = _worker_idle_and_procs(worker_ips, 2222)
    (base_dir / "summary.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("BRUN")
    print(json.dumps(out))
    print("ERUN")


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
        rcfg = json.dumps(args["remote_cfg"])
        py_bin = args["python_bin"]
        # Use PATH prefix so `tilexr-straggler` resolves to the PyTorch-2.10.0 conda bin
        py_dir = str(Path(py_bin).parent).replace("\\", "/")
        r = subprocess.run(
            c_ssh + [f"export PATH={py_dir}:$PATH; {py_bin} -B - {shlex.quote(rcfg)}"],
            input=REMOTE_DRIVER.encode("utf-8"), capture_output=True, timeout=int(args.get("exec_timeout", 1100)), creationflags=NO_WIN,
        )
        so = r.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BRUN\n" in so and "ERUN" in so:
            sys.stdout.write(so.split("BRUN\n", 1)[1].split("ERUN", 1)[0].strip() + "\n")
        else:
            sys.stdout.write(json.dumps({"aborted": "driver_parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 350), "tail": _clean(so[-350:], 350)}) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
