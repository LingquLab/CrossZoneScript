#!/usr/bin/env python3
"""Generic silent-SSH driver for Phase 2A PanGu 32P dynamic control plane acceptance (Case D1/D2/D3)."""

from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import warnings

warnings.simplefilter("ignore")

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _clean(text: object, limit: int = 800) -> str:
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    s = CTRL_RE.sub("?", s)
    return s if len(s) <= limit else s[:limit] + "...[trunc]"


REMOTE_DRIVER = r'''#!/usr/bin/env python3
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
import threading
import time
from pathlib import Path

BIN_RE = re.compile(r"^hccl_probe\.global\.\d+\.1\.bin$")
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
        "busy = [ln.strip() for ln in smi.splitlines() if 'python' in ln.lower() and ln.startswith('|')][:8]\n"
        "me = os.getpid()\n"
        "leftover = []\n"
        "for pid in os.listdir('/proc'):\n"
        "    if not pid.isdigit() or int(pid) == me:\n"
        "        continue\n"
        "    try:\n"
        "        cmd = open(f'/proc/{pid}/cmdline','rb').read().replace(b'\\x00', b' ').decode('utf-8','replace').strip()\n"
        "    except OSError:\n"
        "        continue\n"
        "    if any(k in cmd for k in ('pretrain_omni', 'torchrun', 'tilexr-straggler')):\n"
        "        leftover.append({'pid': int(pid), 'cmd': cmd[:120]})\n"
        "print('BEGIN_CHK')\n"
        "print(json.dumps({'host': os.uname().nodename, 'idle': idle, 'busy': busy, 'leftover': leftover}))\n"
        "print('END_CHK')\n"
    )
    def one(item):
        idx, ip = item
        argv = ["python3", "-B", "-"] if idx == 0 else _ssh_argv(ip, ssh_port, "python3 -B -")
        try:
            p = subprocess.run(argv, input=code, capture_output=True, text=True, timeout=25)
            so = (p.stdout or "").replace("\r", "")
            if "BEGIN_CHK" in so and "END_CHK" in so:
                return str(idx), {"ok": True, "ip": ip, **json.loads(so.split("BEGIN_CHK", 1)[1].split("END_CHK", 1)[0].strip())}
            return str(idx), {"ok": False, "ip": ip, "rc": p.returncode, "err": (p.stderr or "")[-200:]}
        except Exception as exc:
            return str(idx), {"ok": False, "ip": ip, "err": str(exc)[:200]}
    out = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(worker_ips)) as ex:
        for k, v in ex.map(one, list(enumerate(worker_ips))):
            out[k] = v
    return out


def _pick_free_port(start_port):
    for p in range(start_port, start_port + 80):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("0.0.0.0", p))
                return p
            except OSError:
                continue
    raise RuntimeError(f"no free port near {start_port}")


def _scan_v3_frames(path: Path, hpc):
    data = path.read_bytes()
    magic, version, header_size, rank, size, sample_every, generation, frequency, offset_cycles, error_ns = hpc._HEADER.unpack_from(data)
    if version != 3 or header_size != 64:
        return {"ok": False, "err": f"not_v3:{version}:{header_size}"}
    v3 = hpc._V3(data[56])
    cursor = header_size
    signatures = {}
    clock = None
    f85 = []
    f86 = []
    f82 = []
    op_count = 0
    parse_err = None
    try:
        while cursor < len(data):
            kind = data[cursor]
            cursor += 1
            if kind == 0x85 and v3.anchor is not None:
                v3.need_sync = True
            if kind < 0x80 or kind == 0x83:
                _row, cursor = v3.record(kind, data, cursor, clock, signatures)
                op_count += 1
                continue
            if kind in (0x82, 0x86):
                begin, cursor2 = hpc._take(data, cursor, hpc._U64)
                age_ns, cursor2 = hpc._take(data, cursor2, hpc._U64)
                cursor = v3.sync(kind, data, cursor)
                if kind == 0x82:
                    f82.append({"begin": begin, "age_ns": age_ns})
                else:
                    f86.append({"begin": begin, "age_ns": age_ns})
                continue
            if kind == 0x81:
                ident, cursor = hpc._varint(data, cursor)
                comm, cursor = hpc._string(data, cursor)
                op, cursor = hpc._string(data, cursor)
                row, cursor = hpc._fields(data, cursor, hpc._CALL_FIELDS)
                row.update(kind="op", comm=comm, op=op)
                v3.lanes[ident] = hpc._lane(row)
                signatures[ident] = row
                continue
            if kind == 0x85:
                clock, cursor = hpc._fields(data, cursor, hpc._CLOCK_FIELDS)
                cursor = hpc._drift(data, cursor, clock)
                f85.append({
                    "generation": clock.get("generation"),
                    "offset_cycles": clock.get("offset_cycles"),
                    "error_ns": clock.get("error_ns"),
                })
                continue
            if kind == 0x84:
                break
            raise ValueError(f"unknown_frame_{kind}")
    except Exception as exc:
        parse_err = f"{type(exc).__name__}:{exc}"
    return {
        "ok": parse_err is None,
        "err": parse_err,
        "hdr_gen": generation,
        "f82_count": len(f82),
        "f85_count": len(f85),
        "f85_gens": [x["generation"] for x in f85],
        "f85": f85,
        "f86_count": len(f86),
        "f86_ages": [x["age_ns"] for x in f86],
        "op_count": op_count,
    }


def _inspect_capture(capture_dir: Path, world_size: int, step_every: int, train_iters: int, run_perfetto: bool):
    from tilexr_straggler import hccl_probe_compact as hpc
    total_bytes = 0
    total_ops = 0
    single_bin_ok = 0
    bin_name_ok = 0
    bad_bins = []
    compact_ok = 0
    closed_all = True
    dropped_total = 0
    sampled_out_total = 0
    shifts = set()
    compact_errs = []

    frame_85_counts = set()
    frame_86_counts = set()
    frame_85_gens_all = set()
    r0_frames = None
    f86_reset_ok_ranks = 0
    f86_sample_ages = None

    clk_count = 0
    clk_gens_all = set()
    clk_ident_all = set()
    clk_top_match_latest = 0
    clk_batch0_match = 0
    clk_batch0_keys = []
    clk_cal_lens = set()
    clk_has_dyn_events_ranks = 0
    clk_dyn_events_counts = set()
    all_pause_ms = []
    r0_clk_summary = None
    r0_dyn_events = None
    all_err_ns = []

    for r in range(world_size):
        rdir = capture_dir / f"rank{r}"
        bins = sorted(rdir.glob("hccl_probe.*.bin")) if rdir.is_dir() else []
        if len(bins) != 1:
            bad_bins.append({"rank": r, "count": len(bins)})
            continue
        single_bin_ok += 1
        bp = bins[0]
        if BIN_RE.match(bp.name):
            bin_name_ok += 1
        total_bytes += bp.stat().st_size

        try:
            _rk, _sz, recs, st = hpc.read_compact(bp)
            compact_ok += 1
            shifts.add(st.get("time_shift"))
            if not st.get("closed"):
                closed_all = False
            dropped_total += int(st.get("dropped") or 0)
            sampled_out_total += int(st.get("sampled_out") or 0)
            total_ops += len(recs)
        except Exception as exc:
            compact_errs.append(f"r{r}:{str(exc)[:120]}")
            closed_all = False

        fs = _scan_v3_frames(bp, hpc)
        if r == 0:
            r0_frames = {k: fs[k] for k in ("ok", "err", "hdr_gen", "f82_count", "f85_count", "f85_gens", "f86_count", "f86_ages", "op_count")}
        frame_85_counts.add(fs["f85_count"])
        frame_86_counts.add(fs["f86_count"])
        frame_85_gens_all.add(tuple(fs["f85_gens"]))
        if fs["f86_ages"]:
            # After recalibration age_sync should reset (check at least one age == 0 or non-monotonic drop when >=2)
            ages = fs["f86_ages"]
            if any(a == 0 for a in ages) or any(ages[i] < ages[i - 1] for i in range(1, len(ages))):
                f86_reset_ok_ranks += 1
            if r == 0:
                f86_sample_ages = ages[:12]

        cj = rdir / "clock.json"
        b0 = None
        for cand in (rdir / f"batch0-rank{r}.json", capture_dir / f"batch0-rank{r}.json", rdir / "batch0.json"):
            if cand.is_file():
                b0 = cand
                break
        b0_obj = json.loads(b0.read_text(encoding="utf-8")) if b0 is not None else None
        if r == 0 and isinstance(b0_obj, dict):
            clk_batch0_keys = sorted(b0_obj.keys())[:12]
        if cj.is_file():
            clk_count += 1
            d = json.loads(cj.read_text(encoding="utf-8"))
            if isinstance(d.get("error_ns"), (int, float)):
                all_err_ns.append(d["error_ns"])
            cals = d.get("calibrations")
            if isinstance(cals, list):
                clk_cal_lens.add(len(cals))
                cgens = tuple(c.get("generation") for c in cals)
                clk_gens_all.add(cgens)
                if cals and d.get("generation") == cals[-1].get("generation"):
                    clk_top_match_latest += 1
            else:
                clk_cal_lens.add(-1)
                clk_gens_all.add((d.get("generation"),))
            ident_val = d.get("identity")
            clk_ident_all.add(json.dumps(ident_val, sort_keys=True))
            if isinstance(b0_obj, dict):
                b0_gen = b0_obj.get("generation")
                if b0_gen is None and isinstance(b0_obj.get("clock"), dict):
                    b0_gen = b0_obj["clock"].get("generation")
                if b0_gen == d.get("generation"):
                    clk_batch0_match += 1
            if "dynamic_events" in d:
                clk_has_dyn_events_ranks += 1
                devs = d.get("dynamic_events") or []
                clk_dyn_events_counts.add(len(devs))
                for ev in devs:
                    pm = ev.get("pause_ms")
                    if isinstance(pm, (int, float)):
                        all_pause_ms.append(float(pm))
                if r == 0:
                    r0_dyn_events = devs
            if r == 0:
                r0_clk_summary = {
                    "keys": sorted(d.keys()),
                    "generation": d.get("generation"),
                    "identity": ident_val,
                    "has_calibrations": isinstance(cals, list),
                    "calibrations_slim": [
                        {k: c.get(k) for k in ("generation", "step", "error_ns", "offset_cycles", "trigger", "reason") if k in c}
                        for c in (cals or [])
                    ],
                    "has_dynamic_events": "dynamic_events" in d,
                    "error_ns": d.get("error_ns"),
                }

    sampled_steps = max(1, train_iters // step_every)
    b_per_op = round(total_bytes / total_ops, 3) if total_ops else None
    kib_per_rank_step = round(total_bytes / world_size / sampled_steps / 1024.0, 3) if (world_size and sampled_steps) else None
    mib_per_step_32p = round(total_bytes / sampled_steps / (1024.0 * 1024.0), 4) if sampled_steps else None

    rc_an, out_an, err_an = _run(
        ["tilexr-straggler", "analyze-hccl", str(capture_dir), "--minimum-ns", "10000", "--marker-noise-ns", "1000"],
        timeout=180,
    )
    an_status = "other"
    try:
        an_obj = json.loads(out_an)
        an_status = str(an_obj.get("status", "unknown"))
    except Exception:
        if '"status": "complete"' in out_an or '"status":"complete"' in out_an:
            an_status = "complete"

    pf_info = {"skipped": True}
    if run_perfetto:
        pf_path = capture_dir.parent / f"{capture_dir.name}.perfetto.json"
        rc_pf, _out_pf, err_pf = _run(
            ["tilexr-straggler", "export-perfetto", str(capture_dir), "--output", str(pf_path)],
            timeout=180,
        )
        pf_valid = False
        pf_size = 0
        pf_events = 0
        if rc_pf == 0 and pf_path.is_file():
            pf_size = pf_path.stat().st_size
            try:
                pf_obj = json.loads(pf_path.read_text(encoding="utf-8"))
                pf_valid = isinstance(pf_obj, dict) and "traceEvents" in pf_obj
                pf_events = len(pf_obj.get("traceEvents", [])) if pf_valid else 0
            except Exception:
                pf_valid = False
        pf_info = {"rc": rc_pf, "valid": pf_valid, "size": pf_size, "events": pf_events, "err": err_pf[:200]}

    pause_stats = None
    if all_pause_ms:
        pause_stats = {
            "count": len(all_pause_ms),
            "min": round(min(all_pause_ms), 3),
            "median": round(statistics.median(all_pause_ms), 3),
            "max": round(max(all_pause_ms), 3),
        }

    return {
        "single_bin_ok": single_bin_ok,
        "bin_name_global_1_ok": bin_name_ok,
        "bad_bins": bad_bins[:5],
        "compact_ok": compact_ok,
        "compact_closed_all": closed_all,
        "compact_dropped_total": dropped_total,
        "compact_sampled_out_total": sampled_out_total,
        "compact_shifts": sorted(x for x in shifts if x is not None),
        "compact_errs": compact_errs[:5],
        "total_bytes": total_bytes,
        "total_ops": total_ops,
        "b_per_op": b_per_op,
        "kib_per_rank_per_sampled_step": kib_per_rank_step,
        "mib_per_sampled_step_32p": mib_per_step_32p,
        "f85_counts": sorted(frame_85_counts),
        "f86_counts": sorted(frame_86_counts),
        "f85_gens_uniform": len(frame_85_gens_all) == 1,
        "f86_reset_ok_ranks": f86_reset_ok_ranks,
        "f86_r0_ages": f86_sample_ages,
        "r0_frames": r0_frames,
        "clock_count": clk_count,
        "clock_cal_lens": sorted(clk_cal_lens),
        "clock_gens_uniform": len(clk_gens_all) == 1,
        "clock_identity_uniform": len(clk_ident_all) == 1,
        "clock_top_match_latest": clk_top_match_latest,
        "clock_batch0_match": clk_batch0_match,
        "clock_batch0_keys": clk_batch0_keys,
        "clock_error_ns_minmax": [min(all_err_ns), max(all_err_ns)] if all_err_ns else None,
        "clock_has_dyn_events_ranks": clk_has_dyn_events_ranks,
        "clock_dyn_events_counts": sorted(clk_dyn_events_counts),
        "pause_ms_all_ranks": pause_stats,
        "r0_clock": r0_clk_summary,
        "r0_dynamic_events": r0_dyn_events,
        "analyze_rc": rc_an,
        "analyze_status": an_status,
        "analyze_err": err_an[:240],
        "perfetto": pf_info,
    }


def _parse_pangu_losses(log_path: Path):
    losses = {}
    times_ms = []
    text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
    for line in text.splitlines():
        m_it = ITER_RE.search(line)
        if not m_it:
            continue
        it = int(m_it.group(1))
        m_loss = re.search(r"lm loss\s*:\s*([0-9.eE+-]+)", line)
        if not m_loss:
            m_loss = re.search(r"\bloss\s*:\s*([0-9.eE+-]+)", line)
        if m_loss:
            losses[it] = m_loss.group(1)
        m_t = re.search(r"elapsed time per iteration \(ms\)\s*:\s*([0-9.eE+-]+)", line)
        if m_t:
            times_ms.append((it, float(m_t.group(1))))
    return {"losses": losses, "times_ms": times_ms, "tail": text[-600:]}


def _run_round(cfg, spec, master_port, base_dir: Path):
    tag = spec["tag"]
    enable_tilexr = bool(spec["enable_tilexr"])
    train_iters = int(spec["iters"])
    step_every = int(spec.get("step_every", 10))
    extra_env = dict(spec.get("extra_env") or {})
    trig_plan = list(spec.get("trigger_plan") or [])
    run_perfetto = bool(spec.get("run_perfetto", False))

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

    extra_args = list(cfg["pangu_args"])
    for d in cfg.get("mkdir_dirs", []):
        Path(d).mkdir(parents=True, exist_ok=True)
    extra_args += ["--train-iters", str(train_iters), "--seed", "42", "--log-interval", "1"]
    if enable_tilexr:
        extra_args += ["--enable-tilexr", "--tilexr-capture-dir", str(cap_dir), "--tilexr-probe-step-every", str(step_every)]
    else:
        extra_args += ["--disable-tilexr"]

    ascend_keys = (
        "LD_LIBRARY_PATH", "ASCEND_HOME_PATH", "ASCEND_TOOLKIT_HOME",
        "ASCEND_OPP_PATH", "ASCEND_CUSTOM_OPP_PATH", "ATB_HOME_PATH",
        "ASCEND_AICPU_PATH", "TOOLCHAIN_HOME", "PATH",
    )
    inh = cfg.get("inherited_env") or {}
    ascend_exports = [
        f"export {k}={shlex.quote(inh.get(k) or os.environ[k])}"
        for k in ascend_keys
        if (inh.get(k) or os.environ.get(k))
    ]
    base_pypath = inh.get("PYTHONPATH") or os.environ.get("PYTHONPATH", "")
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
                        val = int(m.group(1))
                        if val > max_it:
                            max_it = val
                target = trig_plan[idx]
                if max_it >= int(target["at_iter"]) and cap_dir.is_dir():
                    raw = target["content"]
                    tmp_file.write_text(raw, encoding="utf-8")
                    os.replace(str(tmp_file), str(trig_file))
                    trig_events.append({
                        "name": target["name"],
                        "target_iter": int(target["at_iter"]),
                        "seen_max_iter": max_it,
                        "wall_s": round(time.monotonic() - t0_ref, 3),
                        "bytes": len(raw.encode("utf-8")),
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
            "source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || true",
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
            "def _safe_gdc(device=None):",
            "    res = _orig_gdc(device)",
            "    return (0, 0) if res is None else res",
            "torch.cuda.get_device_capability = _safe_gdc",
            "if hasattr(torch, 'npu') and hasattr(torch.npu, 'get_device_capability'):",
            "    _orig_ngdc = torch.npu.get_device_capability",
            "    def _safe_ngdc(device=None):",
            "        res = _orig_ngdc(device)",
            "        return (0, 0) if res is None else res",
            "    torch.npu.get_device_capability = _safe_ngdc",
            "from PanGu.data_pipeline.tokenizer import tokenizer as _txr_tok",
            "if hasattr(_txr_tok, '_NullTokenizer'):",
            "    _NT = _txr_tok._NullTokenizer",
            "    if not hasattr(_NT, 'unique_identifiers'):",
            "        _NT.unique_identifiers = property(lambda self: {'class': 'NullTokenizer', 'vocab_size': self.vocab_size})",
            "    if not hasattr(_NT, 'pad'):",
            "        _NT.pad = property(lambda self: self._eos_id)",
            "    if not hasattr(_NT, 'eos'):",
            "        _NT.eos = property(lambda self: self._eos_id)",
            "if hasattr(_txr_tok, 'TokenizerAdaptor'):",
            "    _TA = _txr_tok.TokenizerAdaptor",
            "    if not hasattr(_TA, 'pad'):",
            "        _TA.pad = property(lambda self: getattr(self.tokenizer, 'pad', self.eod))",
            "    if not hasattr(_TA, 'eos'):",
            "        _TA.eos = property(lambda self: getattr(self.tokenizer, 'eos', self.eod))",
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
        shell_lines.append("RC=$?")
        shell_lines.append('echo "__NODE_RC=$RC"')
        shell_lines.append("exit $RC")
        script = "\n".join(shell_lines) + "\n"
        t0 = time.monotonic()
        argv = ["bash", "-s"] if node_rank == 0 else _ssh_argv(ip, ssh_port, "bash -s")
        proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        proc.stdin.write(script)
        proc.stdin.close()
        deadline = t0 + cfg.get("round_timeout", 420)
        rc_raw = 0
        while proc.poll() is None:
            if abort_evt.is_set() or time.monotonic() > deadline:
                rc_raw = 124 if time.monotonic() > deadline else 125
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except OSError:
                    pass
                time.sleep(1.5)
                if proc.poll() is None:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except OSError:
                        pass
                if node_rank != 0:
                    subprocess.run(
                        _ssh_argv(ip, ssh_port, f"pkill -9 -f '[l]aunch_omni_{base_dir.name}_{tag}_n{node_rank}' || true"),
                        capture_output=True, text=True, timeout=10,
                    )
                break
            time.sleep(0.5)
        try:
            so, _se = proc.communicate(timeout=5)
        except Exception:
            so = ""
        if rc_raw == 0:
            rc_raw = proc.returncode if proc.returncode is not None else -1
        dt = time.monotonic() - t0
        m = re.search(r"__NODE_RC=(\d+)", so or "")
        rc = int(m.group(1)) if m else rc_raw
        if rc != 0:
            abort_evt.set()
        return str(node_rank), {"ip": ip, "rc": rc, "wall_s": round(dt, 2), "log": str(log_file)}

    t_start = time.monotonic()
    watcher = None
    if trig_plan:
        watcher = threading.Thread(target=_watch_and_trigger, args=(t_start,), daemon=True)
        watcher.start()
    nodes = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(worker_ips)) as ex:
        for k, v in ex.map(launch_one, list(enumerate(worker_ips))):
            nodes[k] = v
    stop_watch.set()
    if watcher is not None:
        watcher.join(timeout=3.0)
    total_wall = round(time.monotonic() - t_start, 2)

    merged_losses = {}
    merged_times = []
    tails = {}
    has_child_err = False
    for k, info in sorted(nodes.items()):
        lp = Path(info["log"])
        parsed = _parse_pangu_losses(lp)
        log_txt = lp.read_text(encoding="utf-8", errors="replace") if lp.is_file() else ""
        if "ChildFailedError" in log_txt or "ERR99999" in log_txt:
            has_child_err = True
        if parsed["losses"] and not merged_losses:
            merged_losses = parsed["losses"]
        if parsed["times_ms"] and not merged_times:
            merged_times = parsed["times_ms"]
        if info["rc"] != 0 or "ChildFailedError" in log_txt:
            lines = log_txt.splitlines()
            errs = [ln.strip()[:200] for ln in lines if any(x in ln for x in ("AssertionError", "ValueError", "RuntimeError", "KeyError", "TypeError", "FileNotFoundError", "AttributeError", "NotImplementedError", "ModuleNotFoundError"))]
            tails[k] = (" | ".join(errs[:6]) + " || " + parsed["tail"][-300:]) if errs else parsed["tail"][-500:]

    all_ok = all(v["rc"] == 0 for v in nodes.values()) and not has_child_err
    env0_p = log_dir / "env0.txt"
    env0_txt = env0_p.read_text(encoding="utf-8", errors="replace").strip() if env0_p.is_file() else ""

    def _stats(pred):
        vals = [t for it, t in merged_times if pred(it)]
        if not vals:
            return None
        return {"n": len(vals), "mean": round(statistics.mean(vals), 3), "median": round(statistics.median(vals), 3), "stdev": round(statistics.stdev(vals), 3) if len(vals) > 1 else 0.0}

    res = {
        "tag": tag,
        "enable_tilexr": enable_tilexr,
        "iters": train_iters,
        "step_every": step_every,
        "master_port": master_port,
        "all_ok": all_ok,
        "wall_s": total_wall,
        "env0": env0_txt.splitlines()[:20],
        "node_rcs": {k: v["rc"] for k, v in sorted(nodes.items())},
        "loss_count": len(merged_losses),
        "_losses": merged_losses,
        "times_all": _stats(lambda k: True),
        "times_steady_gt5": _stats(lambda k: k > 5),
        "times_nonpoll20_gt5": _stats(lambda k: k > 5 and k % 20 != 0),
        "trigger_events": trig_events,
        "fail_tails": tails,
    }
    if enable_tilexr and all_ok:
        res["capture"] = _inspect_capture(cap_dir, len(worker_ips) * 8, step_every, train_iters, run_perfetto)
    return res


def main():
    cfg = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    for _k in ("PATH", "LD_LIBRARY_PATH", "PYTHONPATH"):
        _v = (cfg.get("inherited_env") or {}).get(_k)
        if _v:
            os.environ[_k] = _v
    _pydir = os.path.dirname(sys.executable)
    if _pydir and _pydir not in os.environ.get("PATH", "").split(":"):
        os.environ["PATH"] = f"{_pydir}:" + os.environ.get("PATH", "")
    # Load exact 24L pangu_args from baseline cfg if requested
    if cfg.get("load_args_from_cfg"):
        ref = json.loads(Path(cfg["load_args_from_cfg"]).read_text(encoding="utf-8"))
        cfg["pangu_args"] = ref["pangu_args"]
        if not cfg.get("mkdir_dirs"):
            cfg["mkdir_dirs"] = ref.get("mkdir_dirs", [])

    base_dir = Path(cfg["run_root"])
    base_dir.mkdir(parents=True, exist_ok=True)
    result = {"mode": cfg["mode"], "run_root": str(base_dir), "model_args_len": len(cfg.get("pangu_args", []))}

    pre = _worker_idle_and_procs(cfg["worker_ips"], cfg["worker_ssh_port"])
    result["pre_check"] = {k: {"ok": v.get("ok"), "host": v.get("host"), "idle": v.get("idle"), "leftover": v.get("leftover")} for k, v in pre.items()}
    if not all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") for v in pre.values()):
        result["aborted"] = "workers_not_idle"
        print("BEGIN_DRV_JSON")
        print(json.dumps(result, ensure_ascii=True, separators=(",", ":")))
        print("END_DRV_JSON")
        return 0

    # Slice ranktable for chosen 4 workers
    w_idxs = [int(i) for i in cfg["worker_indices"]]
    tbl = json.loads(Path("/user/config/jobstart_hccl.json").read_bytes())
    by_rank = {int(str(d["rank_id"])): d for d in tbl.get("rank_list", [])}
    rl_sub = []
    rid = 0
    for wi in w_idxs:
        for dev_i in range(8):
            orig = dict(by_rank[wi * 8 + dev_i])
            orig["rank_id"] = str(rid)
            rl_sub.append(orig)
            rid += 1
    rt_sub = dict(tbl)
    rt_sub["rank_count"] = str(len(rl_sub))
    rt_sub["rank_list"] = rl_sub
    rt_dst = base_dir / "jobstart_hccl_sub.json"
    rt_dst.write_text(json.dumps(rt_sub), encoding="utf-8")
    cfg["rank_table_32p"] = str(rt_dst)
    result["worker_indices"] = w_idxs

    # Ensure exact wheel version on all 4 confirmed-idle workers
    exp_ver = cfg["expected_wheel_ver"]
    whl_p = cfg["wheel_path"]
    inst_code = (
        "import importlib.metadata as md, subprocess, sys\n"
        "try:\n"
        "  v = md.version('tilexr-straggler')\n"
        "except Exception:\n"
        "  v = ''\n"
        f"if v != {exp_ver!r}:\n"
        f"  subprocess.run([sys.executable, '-m', 'pip', 'install', '--no-deps', '--force-reinstall', {whl_p!r}], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
        "  v = md.version('tilexr-straggler')\n"
        "print('BEGIN_V'); print(v); print('END_V')\n"
    )
    def ensure_whl(item):
        idx, ip = item
        av = ["python3", "-B", "-"] if idx == 0 else _ssh_argv(ip, cfg["worker_ssh_port"], "python3 -B -")
        p = subprocess.run(av, input=inst_code, capture_output=True, text=True, timeout=90)
        so = (p.stdout or "").replace("\r", "")
        v = so.split("BEGIN_V", 1)[1].split("END_V", 1)[0].strip() if "BEGIN_V" in so and "END_V" in so else f"rc={p.returncode}"
        return str(idx), v
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(cfg["worker_ips"])) as ex:
        whl_chk = dict(ex.map(ensure_whl, list(enumerate(cfg["worker_ips"]))))
    result["wheel_check"] = whl_chk
    if not all(v == exp_ver for v in whl_chk.values()):
        result["aborted"] = "wheel_version_mismatch"
        print("BEGIN_DRV_JSON")
        print(json.dumps(result, ensure_ascii=True, separators=(",", ":")))
        print("END_DRV_JSON")
        return 0

    rounds = []
    port_cursor = int(cfg.get("base_master_port", 29710))
    for spec in cfg["rounds"]:
        p = _pick_free_port(port_cursor)
        port_cursor = p + 11
        rres = _run_round(cfg, spec, p, base_dir)
        rounds.append(rres)
        if not rres["all_ok"]:
            result["aborted"] = f"round_{spec['tag']}_failed"
            break

    # Cross-round loss comparisons against baseline tag
    base_tag = cfg.get("loss_baseline_tag")
    by_tag = {r["tag"]: r for r in rounds}
    loss_cmp = {}
    if base_tag and base_tag in by_tag:
        b_loss = by_tag[base_tag]["_losses"]
        for r in rounds:
            if r["tag"] == base_tag:
                continue
            rl = r["_losses"]
            keys = sorted(set(rl) & set(b_loss))
            mm = sum(1 for k in keys if rl[k] != b_loss[k])
            loss_cmp[r["tag"]] = {"compared": len(keys), "mismatch": mm, "base_len": len(b_loss), "cur_len": len(rl)}
    result["loss_cmp"] = loss_cmp

    # Symmetric overhead calculations for D3
    def _sym(c_tag, a_left, a_right, bucket):
        if not all(t in by_tag for t in (c_tag, a_left, a_right)):
            return None
        c_m = (by_tag[c_tag].get(bucket) or {}).get("mean")
        l_m = (by_tag[a_left].get(bucket) or {}).get("mean")
        r_m = (by_tag[a_right].get(bucket) or {}).get("mean")
        c_md = (by_tag[c_tag].get(bucket) or {}).get("median")
        l_md = (by_tag[a_left].get(bucket) or {}).get("median")
        r_md = (by_tag[a_right].get(bucket) or {}).get("median")
        out = {}
        if c_m and l_m and r_m:
            b = 0.5 * (l_m + r_m)
            out["mean_pct"] = round((c_m - b) / b * 100.0, 4)
            out["delta_mean_ms"] = round(c_m - b, 3)
        if c_md and l_md and r_md:
            b = 0.5 * (l_md + r_md)
            out["median_pct"] = round((c_md - b) / b * 100.0, 4)
            out["delta_median_ms"] = round(c_md - b, 3)
        return out

    ov = {}
    if cfg["mode"] == "phase2a_d3":
        ov["C_default_vs_A1A2_steady"] = _sym("C_default", "A1", "A2", "times_steady_gt5")
        ov["C_default_vs_A1A2_all"] = _sym("C_default", "A1", "A2", "times_all")
        ov["C_sync20_vs_A2A3_steady"] = _sym("C_sync20", "A2", "A3", "times_steady_gt5")
        ov["C_sync20_vs_A2A3_nonpoll20"] = _sym("C_sync20", "A2", "A3", "times_nonpoll20_gt5")
        ov["C_sync20_vs_A2A3_all"] = _sym("C_sync20", "A2", "A3", "times_all")
    result["overheads"] = ov

    # Optional read-only audit of previous run root (batch0 paths, D2 trigger warnings, D2 vs A40 loss check)
    if cfg.get("inspect_prev_root"):
        prev = Path(cfg["inspect_prev_root"])
        prev_info = {}
        try:
            for sub in ("D1", "D2"):
                cdir = prev / sub / "capture"
                if cdir.is_dir():
                    top_names = sorted(p.name for p in cdir.iterdir())
                    b0_files = [p for p in top_names if "batch0" in p]
                    r0_names = sorted(p.name for p in (cdir / "rank0").iterdir()) if (cdir / "rank0").is_dir() else []
                    # Verify batch0-rank<R>.json generation across all 32 ranks
                    b0_match = 0
                    b0_found = 0
                    b0_sample = None
                    for r in range(32):
                        cj = cdir / f"rank{r}" / "clock.json"
                        bp = None
                        for cand in (cdir / f"rank{r}" / f"batch0-rank{r}.json", cdir / f"batch0-rank{r}.json"):
                            if cand.is_file():
                                bp = cand
                                break
                        if cj.is_file() and bp is not None:
                            b0_found += 1
                            cd = json.loads(cj.read_text(encoding="utf-8"))
                            bd = json.loads(bp.read_text(encoding="utf-8"))
                            bg = bd.get("generation") if isinstance(bd, dict) else None
                            if bg is None and isinstance(bd, dict) and isinstance(bd.get("clock"), dict):
                                bg = bd["clock"].get("generation")
                            if bg is None and isinstance(bd, dict) and isinstance(bd.get("records"), list) and bd["records"]:
                                bg = bd["records"][0].get("generation")
                            if bg == cd.get("generation"):
                                b0_match += 1
                            if r == 0:
                                b0_sample = {"path": str(bp.relative_to(cdir)), "keys": sorted(bd.keys())[:16] if isinstance(bd, dict) else [], "gen": bg, "clk_gen": cd.get("generation")}
                    prev_info[f"{sub}_files"] = {
                        "top_batch0_count": len(b0_files),
                        "top_nonrank": [x for x in top_names if not x.startswith("rank")][:12],
                        "rank0_names": r0_names[:16],
                        "b0_found": b0_found,
                        "b0_match_clk_top": b0_match,
                        "b0_sample": b0_sample,
                    }
            # D2 corrupt trigger warnings in logs
            d2_log = prev / "D2" / "logs" / "node0.log"
            if d2_log.is_file():
                warns = [ln.strip()[:200] for ln in d2_log.read_text(encoding="utf-8", errors="replace").splitlines() if any(k in ln for k in ("触发文件", "dynamic", "no-op", "DynamicControl", "recalibrate", ".trigger"))]
                prev_info["D2_log_hits"] = warns[:16]
            # Compare D2 losses from prev summary against A40 in current run + check A_base vs D2 first 5 steps
            psum = prev / "summary.json"
            if psum.is_file():
                pd = json.loads(psum.read_text(encoding="utf-8"))
                p_by = {r["tag"]: r.get("_losses", {}) for r in pd.get("rounds", [])}
                ab_l = p_by.get("A_base", {})
                d2_l = p_by.get("D2", {})
                first5 = {str(k): {"A_base60": ab_l.get(str(k)) or ab_l.get(k), "D2_40": d2_l.get(str(k)) or d2_l.get(k)} for k in (1, 2, 3, 4, 5)}
                prev_info["Abase60_vs_D2_40_first5"] = first5
                if "A40" in by_tag:
                    a40 = by_tag["A40"]["_losses"]
                    d2_int = {int(k): v for k, v in d2_l.items()}
                    ks = sorted(set(a40) & set(d2_int))
                    mm = sum(1 for k in ks if a40[k] != d2_int[k])
                    prev_info["D2_vs_A40"] = {"compared": len(ks), "mismatch": mm, "a40_len": len(a40), "d2_len": len(d2_int)}
                # Also grab LR of step 1..3 from A_base vs D2 logs
                for tg in ("A_base", "D2"):
                    lrs = []
                    for lp in sorted((prev / tg / "logs").glob("node*.log")):
                        txt = lp.read_text(encoding="utf-8", errors="replace")
                        for ln in txt.splitlines():
                            if "learning rate" in ln and ("iteration" in ln):
                                lrs.append(ln.strip()[:180])
                                if len(lrs) >= 3:
                                    break
                        if lrs:
                            break
                    prev_info[f"{tg}_lr_sample"] = lrs
            # Also check D1 clock generation vs batch0 matching inside D1
            # Already checked above! Also check if D1 has any files matching *batch0* anywhere under D1/capture
            b0_glob = sorted(str(p.relative_to(prev / "D1" / "capture")) for p in (prev / "D1" / "capture").rglob("*batch0*"))[:6]
            prev_info["D1_batch0_glob"] = b0_glob
        except Exception as exc:
            prev_info["err"] = f"{type(exc).__name__}:{exc}"
        result["prev_audit"] = prev_info

    # Save full summary (with losses) on SFS Turbo, strip _losses for compact Bridge return
    (base_dir / "summary.json").write_text(json.dumps({"result": result, "rounds": rounds}, indent=2), encoding="utf-8")
    for r in rounds:
        r.pop("_losses", None)
    result["rounds"] = rounds

    if any(not r["all_ok"] for r in rounds):
        time.sleep(4.0)
    post = _worker_idle_and_procs(cfg["worker_ips"], cfg["worker_ssh_port"])
    result["post_check"] = {k: {"ok": v.get("ok"), "idle": v.get("idle"), "leftover": v.get("leftover")} for k, v in post.items()}
    print("BEGIN_DRV_JSON")
    print(json.dumps(result, ensure_ascii=True, separators=(",", ":")))
    print("END_DRV_JSON")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        if not Path(ssh_bin).is_file():
            ssh_bin = shutil.which("ssh") or ssh_bin
        base = [
            ssh_bin, "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=20",
            "-o", "LogLevel=ERROR",
            f"{args.get('entry_user', 'root')}@{args['entry_host']}",
        ]
        cfg_json = json.dumps(args["remote_cfg"], ensure_ascii=True)
        drv_b64 = base64.b64encode(REMOTE_DRIVER.encode("utf-8")).decode("ascii")
        cfg_b64 = base64.b64encode(cfg_json.encode("utf-8")).decode("ascii")
        run_root = args["remote_cfg"]["run_root"]
        wrapper = (
            "import base64, concurrent.futures, json, os, subprocess, sys\n"
            "from pathlib import Path\n"
            f"d = Path({run_root!r})\n"
            "d.mkdir(parents=True, exist_ok=True)\n"
            "drv = d / 'driver.py'\n"
            "cfg_p = d / 'cfg.json'\n"
            f"drv.write_bytes(base64.b64decode({drv_b64!r}))\n"
            f"cfg = json.loads(base64.b64decode({cfg_b64!r}).decode('utf-8'))\n"
            "pool = cfg.pop('auto_pick_pool', None)\n"
            "if pool:\n"
            "    wport = int(cfg.get('worker_ssh_port', 2222))\n"
            "    need = int(cfg.pop('auto_pick_count', 4))\n"
            "    probe = 'import json,os,subprocess; s=subprocess.run([\"npu-smi\",\"info\"],capture_output=True,text=True,timeout=10).stdout; idle=sum(1 for l in s.splitlines() if \"No running processes found in NPU\" in l); hk=os.path.isfile(\"/root/.ssh/id_rsa\"); print(\"BP\"); print(json.dumps({\"i\":idle,\"k\":hk})); print(\"EP\")'\n"
            "    def _chk(item):\n"
            "        wi, ip = int(item[0]), item[1]\n"
            "        av = ['python3','-B','-'] if wi == 0 else ['ssh','-F','none','-T','-i','/root/.ssh/id_rsa','-p',str(wport),'-o','StrictHostKeyChecking=no','-o','UserKnownHostsFile=/dev/null','-o','BatchMode=yes','-o','ConnectTimeout=8','-o','LogLevel=ERROR',f'root@{ip}','python3 -B -']\n"
            "        try:\n"
            "            r = subprocess.run(av, input=probe, capture_output=True, text=True, timeout=18)\n"
            "            so = (r.stdout or '').replace('\\r','')\n"
            "            if 'BP\\n' in so and 'EP' in so:\n"
            "                return wi, ip, json.loads(so.split('BP\\n',1)[1].split('EP',1)[0].strip())\n"
            "        except Exception:\n"
            "            pass\n"
            "        return wi, ip, {'i': -1, 'k': False}\n"
            "    with concurrent.futures.ThreadPoolExecutor(max_workers=len(pool)) as ex:\n"
            "        rows = list(ex.map(_chk, pool))\n"
            "    free = [(wi, ip, st) for wi, ip, st in rows if st.get('i') == 8]\n"
            "    free.sort(key=lambda t: (0 if t[2].get('k') else 1))\n"
            "    if len(free) < need:\n"
            "        print('BEGIN_DRV_JSON'); print(json.dumps({'aborted':'insufficient_idle_workers','need':need,'seen':{str(wi):{'ip':ip,'i':st.get('i')} for wi,ip,st in rows}})); print('END_DRV_JSON'); sys.exit(0)\n"
            "    chosen = free[:need]\n"
            "    if not chosen[0][2].get('k'):\n"
            "        print('BEGIN_DRV_JSON'); print(json.dumps({'aborted':'master_missing_ssh_key','chosen':[c[0] for c in chosen]})); print('END_DRV_JSON'); sys.exit(0)\n"
            "    cfg['worker_indices'] = [c[0] for c in chosen]\n"
            "    cfg['worker_ips'] = [c[1] for c in chosen]\n"
            "    inh_keys = ('LD_LIBRARY_PATH','PYTHONPATH','ASCEND_HOME_PATH','ASCEND_TOOLKIT_HOME','ASCEND_OPP_PATH','ASCEND_CUSTOM_OPP_PATH','ATB_HOME_PATH','ASCEND_AICPU_PATH','TOOLCHAIN_HOME','PATH')\n"
            "    cfg['inherited_env'] = {k: os.environ[k] for k in inh_keys if os.environ.get(k)}\n"
            "    _pd = os.path.dirname(sys.executable)\n"
            "    cfg['inherited_env']['PATH'] = f'{_pd}:' + cfg['inherited_env'].get('PATH', '')\n"
            "    cfg_p.write_text(json.dumps(cfg), encoding='utf-8')\n"
            "    if chosen[0][0] == 0:\n"
            "        p = subprocess.run([sys.executable, '-B', str(drv), str(cfg_p)], capture_output=False)\n"
            "    else:\n"
            "        m_ip = chosen[0][1]\n"
            "        py_bin = sys.executable\n"
            "        av = ['ssh','-F','none','-T','-i','/root/.ssh/id_rsa','-p',str(wport),'-o','StrictHostKeyChecking=no','-o','UserKnownHostsFile=/dev/null','-o','BatchMode=yes','-o','ConnectTimeout=15','-o','ServerAliveInterval=30','-o','ServerAliveCountMax=25','-o','LogLevel=ERROR',f'root@{m_ip}',f'{py_bin} -B {str(drv)!r} {str(cfg_p)!r}']\n"
            "        p = subprocess.run(av, capture_output=False)\n"
            "    sys.exit(p.returncode)\n"
            "else:\n"
            "    cfg_p.write_text(json.dumps(cfg), encoding='utf-8')\n"
            "    p = subprocess.run([sys.executable, '-B', str(drv), str(cfg_p)], capture_output=False)\n"
            "    sys.exit(p.returncode)\n"
        )
        p = subprocess.run(
            base + ["PY=/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3.11; [ -x \"$PY\" ] || PY=python3; \"$PY\" -B -"],
            input=wrapper.encode("utf-8"),
            capture_output=True,
            timeout=int(args.get("exec_timeout", 900)),
            creationflags=NO_WIN,
        )
        so = p.stdout.decode("utf-8", "replace").replace("\r", "")
        se = p.stderr.decode("utf-8", "replace").replace("\r", "")
        if "BEGIN_DRV_JSON" in so and "END_DRV_JSON" in so:
            body = so.split("BEGIN_DRV_JSON", 1)[1].split("END_DRV_JSON", 1)[0].strip()
            sys.stdout.write(body + "\n")
            return 0
        sys.stdout.write(json.dumps({"rc": p.returncode, "err": _clean(se, 500), "tail": _clean(so[-600:], 600)}) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())