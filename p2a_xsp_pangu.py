#!/usr/bin/env python3
"""Generic balanced 2-superpod PanGu acceptance driver (128P/64P/32P/16P) for Phase 2A rdma_ndr verification."""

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


def _ssh_argv(host, port, cmd):
    return [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", str(port),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR",
        f"root@{host}", cmd,
    ]


def _probe_hosts(vc_hosts, node_l1, ssh_port, py_bin):
    code = (
        "import json, os, re, subprocess\n"
        "smi = subprocess.run(['npu-smi','info'], capture_output=True, text=True, timeout=10).stdout\n"
        "idle = sum(1 for ln in smi.splitlines() if 'No running processes found in NPU' in ln)\n"
        "busy = []\n"
        "for ln in smi.splitlines():\n"
        "  t = ln.strip()\n"
        "  if t.startswith('|') and re.search(r'\\|\\s*\\d+\\s+\\|\\s*\\d+\\s+\\|', t) and 'No running' not in t:\n"
        "    busy.append(t[:80])\n"
        "eth0 = ''\n"
        "for ln in subprocess.run(['ip','-4','-o','addr','show','eth0'], capture_output=True, text=True, timeout=5).stdout.splitlines():\n"
        "  ps = ln.split()\n"
        "  if len(ps) >= 4: eth0 = ps[3].split('/')[0]\n"
        "me = os.getpid()\n"
        "leftover = []\n"
        "for pid in os.listdir('/proc'):\n"
        "  if not pid.isdigit() or int(pid) == me: continue\n"
        "  try: cmd = open(f'/proc/{pid}/cmdline','rb').read().replace(b'\\x00', b' ').decode('utf-8','replace').strip()\n"
        "  except OSError: continue\n"
        "  if any(k in cmd for k in ('pretrain_omni', 'launch_omni_', 'tilexr-straggler')):\n"
        "    leftover.append(int(pid))\n"
        "print('BC'); print(json.dumps({'idle': idle, 'eth0': eth0, 'busy0': busy[0] if busy else '', 'leftover': leftover})); print('EC')\n"
    )
    def one(item):
        i, h = item
        av = [py_bin, "-B", "-"] if i == 0 else _ssh_argv(h, ssh_port, f"{py_bin} -B -")
        try:
            p = subprocess.run(av, input=code, capture_output=True, text=True, timeout=25)
            so = (p.stdout or "").replace("\r", "")
            if "BC\n" in so and "EC" in so:
                return i, {"ok": True, "host": h, "l1": node_l1.get(i, ""), **json.loads(so.split("BC\n", 1)[1].split("EC", 1)[0].strip())}
        except Exception as exc:
            return i, {"ok": False, "err": str(exc)[:120]}
        return i, {"ok": False, "rc": p.returncode}
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(16, len(vc_hosts))) as ex:
        return dict(ex.map(one, enumerate(vc_hosts)))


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
    _m, version, header_size, _r, _s, _se, generation, _f, _o, _e = hpc._HEADER.unpack_from(data)
    if version != 3 or header_size != 64:
        return {"ok": False, "err": f"not_v3:{version}:{header_size}"}
    v3 = hpc._V3(data[56])
    cursor = header_size
    signatures = {}
    clock = None
    f85, f86 = [], []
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
                if kind == 0x86:
                    f86.append(age_ns)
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
                f85.append(clock.get("generation"))
                continue
            if kind == 0x84:
                break
            raise ValueError(f"unknown_frame_{kind}")
    except Exception as exc:
        parse_err = f"{type(exc).__name__}:{exc}"
    return {
        "ok": parse_err is None, "err": parse_err, "hdr_gen": generation,
        "f85_count": len(f85), "f85_gens": f85,
        "f86_count": len(f86), "f86_ages": f86, "op_count": op_count,
    }


def _mm(arr):
    if not arr:
        return None
    return {"n": len(arr), "min": round(min(arr), 3), "median": round(statistics.median(arr), 3), "max": round(max(arr), 3)}


def _inspect_capture(capture_dir: Path, world_size: int, step_every: int, train_iters: int, run_perfetto: bool):
    from tilexr_straggler import hccl_probe_compact as hpc
    total_bytes = total_ops = single_bin_ok = bin_name_ok = compact_ok = 0
    closed_all = True
    dropped_total = sampled_out_total = 0
    shifts = set()
    compact_errs, bad_bins = [], []
    f85_counts, f86_counts, f85_gens_all = set(), set(), set()
    f86_reset_ok = 0
    r0_ages_sample = None
    r0_f85_gens = None
    r0_reset_pairs = []

    half = world_size // 2
    clk_count = clk_top_match = clk_b0_match = clk_has_dyn = 0
    clk_cal_lens, clk_gens_all, clk_idents, clk_dyn_counts = set(), set(), set(), set()
    l1_backends, l1_transports, l0_backends = set(), set(), set()
    err_spa, err_spb, err_all, pause_all, repub_ms = [], [], [], [], []
    r0_dyn_events = None
    r0_domains = None
    r0_timings = None
    spb_domains = None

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
            compact_errs.append(f"r{r}:{str(exc)[:100]}")
            closed_all = False

        fs = _scan_v3_frames(bp, hpc)
        f85_counts.add(fs["f85_count"])
        f86_counts.add(fs["f86_count"])
        f85_gens_all.add(tuple(fs["f85_gens"]))
        ages = fs["f86_ages"]
        if ages:
            drops = [(ages[i - 1], ages[i]) for i in range(1, len(ages)) if ages[i] < ages[i - 1]]
            if any(a == 0 for a in ages) or drops:
                f86_reset_ok += 1
            if r == 0:
                r0_ages_sample = ages[:10]
                r0_reset_pairs = [[round(a / 1e9, 3), round(b / 1e9, 3)] for a, b in drops[:8]]
        if r == 0:
            r0_f85_gens = fs["f85_gens"]

        cj = rdir / "clock.json"
        b0 = capture_dir / f"batch0-rank{r}.json"
        if not b0.is_file():
            b0 = rdir / f"batch0-rank{r}.json"
        b0_obj = json.loads(b0.read_text(encoding="utf-8")) if b0.is_file() else None
        if cj.is_file():
            clk_count += 1
            d = json.loads(cj.read_text(encoding="utf-8"))
            en = d.get("error_ns")
            if isinstance(en, (int, float)):
                err_all.append(en)
                (err_spa if r < half else err_spb).append(en)
            for dm in d.get("domains", []):
                if dm.get("level") == 1:
                    l1_backends.add(dm.get("backend"))
                    l1_transports.add(dm.get("transport"))
                elif dm.get("level") == 0:
                    l0_backends.add(dm.get("backend"))
            cals = d.get("calibrations")
            if isinstance(cals, list):
                clk_cal_lens.add(len(cals))
                clk_gens_all.add(tuple(c.get("generation") for c in cals))
                if cals and d.get("generation") == cals[-1].get("generation"):
                    clk_top_match += 1
            else:
                clk_cal_lens.add(-1)
                clk_gens_all.add((d.get("generation"),))
            clk_idents.add(d.get("identity"))
            if isinstance(b0_obj, dict):
                bg = b0_obj.get("generation")
                if bg is None and isinstance(b0_obj.get("clock"), dict):
                    bg = b0_obj["clock"].get("generation")
                if bg == d.get("generation"):
                    clk_b0_match += 1
            if "dynamic_events" in d:
                clk_has_dyn += 1
                devs = d.get("dynamic_events") or []
                clk_dyn_counts.add(len(devs))
                for ev in devs:
                    if isinstance(ev.get("pause_ms"), (int, float)):
                        pause_all.append(float(ev["pause_ms"]))
                    rc_ev = (ev.get("results") or {}).get("recalibrate") or {}
                    if isinstance(rc_ev.get("republish_ns"), (int, float)):
                        repub_ms.append(rc_ev["republish_ns"] / 1e6)
                if r == 0:
                    r0_dyn_events = devs
            if r == 0:
                r0_timings = d.get("timings_ns")
                r0_domains = [{k: dm.get(k) for k in ("level", "leader", "transport", "backend", "error_cycles", "create_ns", "measure_ns", "destroy_ns")} for dm in d.get("domains", [])]
            if r == half:
                spb_domains = [{k: dm.get(k) for k in ("level", "leader", "transport", "backend", "error_cycles", "create_ns", "measure_ns", "destroy_ns")} for dm in d.get("domains", [])]

    sampled_steps = max(1, train_iters // step_every)
    rc_an, out_an, err_an = _run(
        ["tilexr-straggler", "analyze-hccl", str(capture_dir), "--minimum-ns", "10000", "--marker-noise-ns", "1000"],
        timeout=300,
    )
    an_status = "other"
    try:
        an_status = str(json.loads(out_an).get("status", "unknown"))
    except Exception:
        if '"status": "complete"' in out_an or '"status":"complete"' in out_an:
            an_status = "complete"

    pf_info = {"skipped": True}
    if run_perfetto:
        pf_path = capture_dir.parent / f"{capture_dir.name}.perfetto.json"
        rc_pf, _o, err_pf = _run(["tilexr-straggler", "export-perfetto", str(capture_dir), "--output", str(pf_path)], timeout=300)
        pf_valid = False
        pf_size = 0
        pf_events = None
        if rc_pf == 0 and pf_path.is_file():
            pf_size = pf_path.stat().st_size
            if pf_size <= 400 * 1024 * 1024:
                try:
                    obj = json.loads(pf_path.read_text(encoding="utf-8"))
                    pf_valid = isinstance(obj, dict) and "traceEvents" in obj
                    pf_events = len(obj.get("traceEvents", [])) if pf_valid else 0
                except Exception:
                    pf_valid = False
            else:
                with pf_path.open("rb") as f:
                    head = f.read(128)
                    f.seek(max(0, pf_size - 64))
                    tail = f.read(64)
                pf_valid = (b"traceEvents" in head) and tail.rstrip().endswith(b"}")
        pf_info = {"rc": rc_pf, "valid": pf_valid, "size": pf_size, "events": pf_events, "err": err_pf[:200]}

    return {
        "world_size": world_size,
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
        "b_per_op": round(total_bytes / total_ops, 3) if total_ops else None,
        "kib_per_rank_step": round(total_bytes / world_size / sampled_steps / 1024.0, 3) if sampled_steps else None,
        "mib_per_step_all": round(total_bytes / sampled_steps / (1024.0 * 1024.0), 4) if sampled_steps else None,
        "f85_counts": sorted(f85_counts),
        "f85_gens_uniform": len(f85_gens_all) == 1,
        "r0_f85_gens": r0_f85_gens,
        "f86_counts_minmax": [min(f86_counts), max(f86_counts)] if f86_counts else [],
        "f86_reset_ok_ranks": f86_reset_ok,
        "r0_reset_pairs_s": r0_reset_pairs,
        "clock_count": clk_count,
        "l0_backends": sorted(str(x) for x in l0_backends),
        "l1_backends": sorted(str(x) for x in l1_backends),
        "l1_transports": sorted(str(x) for x in l1_transports),
        "error_ns_spa": _mm(err_spa),
        "error_ns_spb": _mm(err_spb),
        "error_ns_all": _mm(err_all),
        "clock_cal_lens": sorted(clk_cal_lens),
        "clock_gens_uniform": len(clk_gens_all) == 1,
        "clock_identity_uniform": len(clk_idents) == 1,
        "clock_top_match_latest": clk_top_match,
        "clock_batch0_match": clk_b0_match,
        "clock_has_dyn_events_ranks": clk_has_dyn,
        "clock_dyn_events_counts": sorted(clk_dyn_counts),
        "pause_ms_all": _mm(pause_all),
        "republish_ms_all": _mm(repub_ms),
        "r0_timings_ns": r0_timings,
        "r0_domains": r0_domains,
        "spb_rank0_domains": spb_domains,
        "r0_dynamic_events": r0_dyn_events,
        "analyze_rc": rc_an,
        "analyze_status": an_status,
        "analyze_err": err_an[:240],
        "perfetto": pf_info,
    }


def _parse_pangu_losses(log_path: Path):
    losses, times_ms = {}, []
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
    return {"losses": losses, "times_ms": times_ms, "tail": text[-600:]}


def _run_round(cfg, spec, chosen_hosts, chosen_idxs, master_addr, rt_path, master_port, base_dir: Path):
    tag = spec["tag"]
    enable_tilexr = bool(spec["enable_tilexr"])
    train_iters = int(spec["iters"])
    step_every = int(spec.get("step_every", 10))
    extra_env = dict(spec.get("extra_env") or {})
    trig_plan = list(spec.get("trigger_plan") or [])
    run_perfetto = bool(spec.get("run_perfetto", False))
    psrc = cfg["pangu_source"]
    ssh_port = int(cfg.get("worker_ssh_port", 2222))
    run_dir = base_dir / tag
    log_dir = run_dir / "logs"
    cap_dir = run_dir / "capture"
    log_dir.mkdir(parents=True, exist_ok=True)
    if enable_tilexr and cap_dir.exists():
        shutil.rmtree(cap_dir)

    plib = subprocess.run(["tilexr-straggler", "probe-lib"], capture_output=True, text=True, timeout=15).stdout.strip()
    extra_args = list(cfg["pangu_args"]) + ["--train-iters", str(train_iters), "--seed", "42", "--log-interval", "1"]
    if enable_tilexr:
        extra_args += ["--enable-tilexr", "--tilexr-capture-dir", str(cap_dir), "--tilexr-probe-step-every", str(step_every)]
    else:
        extra_args += ["--disable-tilexr"]

    ascend_keys = ("LD_LIBRARY_PATH", "ASCEND_HOME_PATH", "ASCEND_TOOLKIT_HOME", "ASCEND_OPP_PATH", "ASCEND_CUSTOM_OPP_PATH", "ATB_HOME_PATH", "ASCEND_AICPU_PATH", "TOOLCHAIN_HOME", "PATH")
    inh = cfg.get("inherited_env") or {}
    ascend_exports = [f"export {k}={shlex.quote(inh.get(k) or os.environ[k])}" for k in ascend_keys if (inh.get(k) or os.environ.get(k))]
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
                    try: txt = lp.read_text(encoding="utf-8", errors="replace")
                    except OSError: continue
                    for m in ITER_RE.finditer(txt):
                        val = int(m.group(1))
                        if val > max_it:
                            max_it = val
                target = trig_plan[idx]
                if max_it >= int(target["at_iter"]) and cap_dir.is_dir():
                    raw = target["content"]
                    tmp_file.write_text(raw, encoding="utf-8")
                    os.replace(str(tmp_file), str(trig_file))
                    trig_events.append({"name": target["name"], "target_iter": int(target["at_iter"]), "seen_max_iter": max_it, "wall_s": round(time.monotonic() - t0_ref, 3)})
                    idx += 1
                    continue
                stop_watch.wait(0.10)
        except Exception as exc:
            trig_events.append({"error": f"{type(exc).__name__}:{exc}"})

    my_host = os.uname().nodename
    def launch_one(item):
        nr, h = item
        log_file = log_dir / f"node{nr}.log"
        local_tmp = cfg["local_tmp_root"]
        plog_dir = f"{local_tmp}/plog/{base_dir.name}_{tag}/n{nr}"
        pycache_dir = f"{local_tmp}/pycache/{base_dir.name}_{tag}/n{nr}"
        launch_py = f"{local_tmp}/launch_omni_{base_dir.name}_{tag}_n{nr}.py"
        unset_keys = list(ENV_UNSET) + ([] if enable_tilexr else ["LD_PRELOAD"])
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
            f"export RANK_TABLE_FILE={str(rt_path)!r}",
            "export HCCL_DETERMINISTIC=true",
            "export TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1",
            "export HCCL_WHITELIST_DISABLE=1",
            "export GLOO_SOCKET_IFNAME=eth0",
            "export HCCL_SOCKET_IFNAME=eth0",
            "export CUDA_DEVICE_MAX_CONNECTIONS=1",
            "export PYTHONUNBUFFERED=1",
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
        shell_lines.append("env | grep -E '^(LD_PRELOAD|TILEXR_|IBV_|RDMAV_|PANGU_TILEXR_)' | sort > " + shlex.quote(str(log_dir / f"env{nr}.txt")) + " || true")
        arg_str = " ".join(shlex.quote(str(x)) for x in extra_args)
        py_dir = os.path.dirname(sys.executable)
        shell_lines.append(
            f"{py_dir}/torchrun --nnodes={len(chosen_hosts)} --nproc_per_node=8 "
            f"--node_rank={nr} --master_addr={master_addr} --master_port={master_port} "
            f"{shlex.quote(launch_py)} {arg_str} >{shlex.quote(str(log_file))} 2>&1"
        )
        shell_lines.append("RC=$?")
        shell_lines.append('echo "__NODE_RC=$RC"')
        shell_lines.append("exit $RC")
        script = "\n".join(shell_lines) + "\n"
        t0 = time.monotonic()
        argv = ["bash", "-s"] if h.startswith(my_host + ".") or h == my_host else _ssh_argv(h, ssh_port, "bash -s")
        proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        proc.stdin.write(script)
        proc.stdin.close()
        deadline = t0 + cfg.get("round_timeout", 420)
        rc_raw = 0
        while proc.poll() is None:
            if abort_evt.is_set() or time.monotonic() > deadline:
                rc_raw = 124 if time.monotonic() > deadline else 125
                try: os.killpg(proc.pid, signal.SIGTERM)
                except OSError: pass
                time.sleep(1.5)
                if proc.poll() is None:
                    try: os.killpg(proc.pid, signal.SIGKILL)
                    except OSError: pass
                if argv[0] == "ssh":
                    subprocess.run(_ssh_argv(h, ssh_port, f"pkill -9 -f '[l]aunch_omni_{base_dir.name}_{tag}_n{nr}' || true"), capture_output=True, text=True, timeout=10)
                break
            time.sleep(0.5)
        try: so, _se = proc.communicate(timeout=5)
        except Exception: so = ""
        if rc_raw == 0:
            rc_raw = proc.returncode if proc.returncode is not None else -1
        m = re.search(r"__NODE_RC=(\d+)", so or "")
        rc = int(m.group(1)) if m else rc_raw
        if rc != 0:
            abort_evt.set()
        return str(nr), {"wi": chosen_idxs[nr], "rc": rc, "wall_s": round(time.monotonic() - t0, 2), "log": str(log_file)}

    t_start = time.monotonic()
    watcher = None
    if trig_plan:
        watcher = threading.Thread(target=_watch_and_trigger, args=(t_start,), daemon=True)
        watcher.start()
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(chosen_hosts)) as ex:
        nodes = dict(ex.map(launch_one, enumerate(chosen_hosts)))
    stop_watch.set()
    if watcher is not None:
        watcher.join(timeout=3.0)
    total_wall = round(time.monotonic() - t_start, 2)

    merged_losses, merged_times, tails = {}, [], {}
    has_child_err = False
    for k, info in sorted(nodes.items(), key=lambda kv: int(kv[0])):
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
            errs = [ln.strip()[:200] for ln in log_txt.splitlines() if any(x in ln for x in ("AssertionError", "ValueError", "RuntimeError", "KeyError", "TypeError", "FileNotFoundError", "AttributeError", "NotImplementedError", "ModuleNotFoundError"))]
            if len(tails) < 2:
                tails[k] = (" | ".join(errs[:5]) + " || " + parsed["tail"][-250:]) if errs else parsed["tail"][-450:]

    all_ok = all(v["rc"] == 0 for v in nodes.values()) and not has_child_err
    env0 = (log_dir / "env0.txt").read_text(errors="replace").splitlines()[:16] if (log_dir / "env0.txt").is_file() else []
    trig_warns = []
    if trig_plan:
        for lp in sorted(log_dir.glob("node*.log")):
            if lp.is_file():
                hits = [ln.strip()[:180] for ln in lp.read_text(errors="replace").splitlines() if "动态触发文件" in ln or "no-op" in ln]
                if hits:
                    trig_warns = hits[:10]
                    break

    def _stats(pred):
        vals = [t for it, t in merged_times if pred(it)]
        if not vals:
            return None
        return {"n": len(vals), "mean": round(statistics.mean(vals), 3), "median": round(statistics.median(vals), 3), "stdev": round(statistics.stdev(vals), 3) if len(vals) > 1 else 0.0}

    res = {
        "tag": tag, "enable_tilexr": enable_tilexr, "iters": train_iters, "step_every": step_every,
        "master_port": master_port, "all_ok": all_ok, "wall_s": total_wall, "env0": env0,
        "node_rcs": {k: v["rc"] for k, v in sorted(nodes.items(), key=lambda kv: int(kv[0]))},
        "loss_count": len(merged_losses), "_losses": merged_losses,
        "times_all": _stats(lambda k: True),
        "times_steady_gt5": _stats(lambda k: k > 5),
        "times_nonpoll20_gt5": _stats(lambda k: k > 5 and k % 20 != 0),
        "trigger_events": trig_events, "trigger_warns": trig_warns, "fail_tails": tails,
    }
    if enable_tilexr and all_ok:
        res["capture"] = _inspect_capture(cap_dir, len(chosen_hosts) * 8, step_every, train_iters, run_perfetto)
    return res


def main():
    cfg = json.loads(sys.argv[1])
    if cfg.get("load_args_from_cfg"):
        ref = json.loads(Path(cfg["load_args_from_cfg"]).read_text(encoding="utf-8"))
        cfg["pangu_args"] = ref["pangu_args"]
    py_dir = os.path.dirname(sys.executable)
    os.environ["PATH"] = f"{py_dir}:" + os.environ.get("PATH", "")

    base_dir = Path(cfg["run_root"])
    base_dir.mkdir(parents=True, exist_ok=True)
    vc_hosts = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
    rt = json.loads(Path("/user/config/jobstart_hccl.json").read_bytes())
    by_rank = {int(str(d["rank_id"])): d for d in rt.get("rank_list", [])}
    node_l1 = {ni: next((str(lv.get("net_instance_id")) for lv in by_rank[ni * 8].get("level_list", []) if int(lv.get("net_layer")) == 1), "") for ni in range(len(vc_hosts))}

    pre = _probe_hosts(vc_hosts, node_l1, int(cfg.get("worker_ssh_port", 2222)), sys.executable)
    l1_groups = {}
    busy_info = {}
    for i, v in sorted(pre.items()):
        if v.get("ok") and v.get("idle") == 8 and not v.get("leftover") and v.get("eth0"):
            l1_groups.setdefault(v["l1"], []).append(i)
        else:
            busy_info[str(i)] = {"idle": v.get("idle"), "l1": node_l1.get(i, "")[:8], "busy0": v.get("busy0", ""), "leftover": v.get("leftover")}

    sp_keys = sorted(l1_groups.keys())
    if len(sp_keys) < 2:
        print("BEGIN_DRV_JSON"); print(json.dumps({"aborted": "need_2_idle_superpods", "l1_idle": {k[:8]: len(vs) for k, vs in l1_groups.items()}, "busy_info": busy_info})); print("END_DRV_JSON"); return 0

    min_per_sp = min(len(l1_groups[sp_keys[0]]), len(l1_groups[sp_keys[1]]))
    max_k = int(cfg.get("max_per_sp", 8))
    min_k = int(cfg.get("min_per_sp", 2))
    cands = [k for k in (8, 4, 2, 1) if min_k <= k <= min(min_per_sp, max_k)]
    if not cands:
        print("BEGIN_DRV_JSON"); print(json.dumps({"aborted": "insufficient_per_sp", "min_per_sp": min_per_sp, "need": min_k, "busy_info": busy_info})); print("END_DRV_JSON"); return 0

    per_sp = cands[0]
    chosen_idxs = sorted(l1_groups[sp_keys[0]])[:per_sp] + sorted(l1_groups[sp_keys[1]])[:per_sp]
    chosen_hosts = [vc_hosts[i] for i in chosen_idxs]
    master_addr = pre[chosen_idxs[0]]["eth0"]
    world_size = len(chosen_idxs) * 8

    # Slice ranktable (or use full if 128P)
    if world_size == len(vc_hosts) * 8:
        rt_path = Path("/user/config/jobstart_hccl.json")
    else:
        rl_sub = []
        rid = 0
        for wi in chosen_idxs:
            for dev_i in range(8):
                orig = dict(by_rank[wi * 8 + dev_i])
                orig["rank_id"] = str(rid)
                rl_sub.append(orig)
                rid += 1
        rt_sub = dict(rt)
        rt_sub["rank_count"] = str(len(rl_sub))
        rt_sub["rank_list"] = rl_sub
        rt_path = base_dir / "jobstart_hccl_sub.json"
        rt_path.write_text(json.dumps(rt_sub), encoding="utf-8")

    result = {
        "mode": cfg["mode"], "run_root": str(base_dir), "world_size": world_size,
        "per_sp": per_sp, "chosen_indices": chosen_idxs, "busy_info": busy_info,
        "sp_ids": [sp_keys[0][:16], sp_keys[1][:16]],
    }

    rounds = []
    port_cursor = int(cfg.get("base_master_port", 29720))
    for spec in cfg["rounds"]:
        p = _pick_free_port(port_cursor)
        port_cursor = p + 11
        rres = _run_round(cfg, spec, chosen_hosts, chosen_idxs, master_addr, rt_path, p, base_dir)
        rounds.append(rres)
        if not rres["all_ok"]:
            result["aborted"] = f"round_{spec['tag']}_failed"
            break

    by_tag = {r["tag"]: r for r in rounds}
    base_tag = cfg.get("loss_baseline_tag")
    loss_cmp = {}
    if base_tag and base_tag in by_tag:
        b_loss = by_tag[base_tag]["_losses"]
        for r in rounds:
            if r["tag"] == base_tag: continue
            rl = r["_losses"]
            ks = sorted(set(rl) & set(b_loss))
            loss_cmp[r["tag"]] = {"compared": len(ks), "mismatch": sum(1 for k in ks if rl[k] != b_loss[k])}
    if "D2" in by_tag and "A40" in by_tag:
        d2l, a40l = by_tag["D2"]["_losses"], by_tag["A40"]["_losses"]
        ks = sorted(set(d2l) & set(a40l))
        loss_cmp["D2_vs_A40"] = {"compared": len(ks), "mismatch": sum(1 for k in ks if d2l[k] != a40l[k])}
    result["loss_cmp"] = loss_cmp

    def _sym(c_tag, l_tag, r_tag, bucket):
        if not all(t in by_tag for t in (c_tag, l_tag, r_tag)): return None
        cm, lm, rm = [(by_tag[t].get(bucket) or {}).get("mean") for t in (c_tag, l_tag, r_tag)]
        cd, ld, rd = [(by_tag[t].get(bucket) or {}).get("median") for t in (c_tag, l_tag, r_tag)]
        out = {}
        if cm and lm and rm:
            b = 0.5 * (lm + rm)
            out["mean_pct"] = round((cm - b) / b * 100.0, 4)
            out["delta_mean_ms"] = round(cm - b, 3)
        if cd and ld and rd:
            b = 0.5 * (ld + rd)
            out["median_pct"] = round((cd - b) / b * 100.0, 4)
            out["delta_median_ms"] = round(cd - b, 3)
        return out

    ov = {}
    if cfg["mode"] == "xsp_d3":
        ov["C_default_vs_A1A2_steady"] = _sym("C_default", "A1", "A2", "times_steady_gt5")
        ov["C_default_vs_A1A2_all"] = _sym("C_default", "A1", "A2", "times_all")
        ov["C_sync20_vs_A2A3_steady"] = _sym("C_sync20", "A2", "A3", "times_steady_gt5")
        ov["C_sync20_vs_A2A3_nonpoll20"] = _sym("C_sync20", "A2", "A3", "times_nonpoll20_gt5")
        ov["C_sync20_vs_A2A3_all"] = _sym("C_sync20", "A2", "A3", "times_all")
    result["overheads"] = ov

    (base_dir / "summary.json").write_text(json.dumps({"result": result, "rounds": rounds}, indent=2), encoding="utf-8")
    for r in rounds:
        r.pop("_losses", None)
    result["rounds"] = rounds

    post = _probe_hosts(chosen_hosts, {i: "" for i in range(len(chosen_hosts))}, int(cfg.get("worker_ssh_port", 2222)), sys.executable)
    result["post_idle_ok"] = sum(1 for v in post.values() if v.get("ok") and v.get("idle") == 8 and not v.get("leftover"))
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
        cfg_json = json.dumps(args["remote_cfg"], ensure_ascii=True)
        drv_b64 = base64.b64encode(REMOTE_DRIVER.encode("utf-8")).decode("ascii")
        cfg_b64 = base64.b64encode(cfg_json.encode("utf-8")).decode("ascii")
        py_bin = args["remote_cfg"]["python_bin"]
        run_root = args["remote_cfg"]["run_root"]
        wrap = (
            f"import base64, pathlib, subprocess, sys\n"
            f"d = pathlib.Path({run_root!r}); d.mkdir(parents=True, exist_ok=True)\n"
            f"drv = d / 'driver.py'\n"
            f"drv.write_bytes(base64.b64decode({drv_b64!r}))\n"
            f"cfg = base64.b64decode({cfg_b64!r}).decode('utf-8')\n"
            f"r = subprocess.run([sys.executable, '-B', str(drv), cfg], capture_output=False)\n"
            f"sys.exit(r.returncode)\n"
        )
        cmd = [
            ssh_bin, "-F", "none", "-T", "-i", args["key_path"], "-p", str(int(args["entry_port"])),
            "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
            "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=30",
            "-o", "LogLevel=ERROR", f"{args.get('entry_user', 'root')}@{args['entry_host']}",
            f"{py_bin} -B -",
        ]
        p = subprocess.run(cmd, input=wrap.encode("utf-8"), capture_output=True, timeout=int(args.get("exec_timeout", 900)), creationflags=NO_WIN)
        so = p.stdout.decode("utf-8", "replace").replace("\r", "")
        se = p.stderr.decode("utf-8", "replace").replace("\r", "")
        if "BEGIN_DRV_JSON" in so and "END_DRV_JSON" in so:
            sys.stdout.write(so.split("BEGIN_DRV_JSON", 1)[1].split("END_DRV_JSON", 1)[0].strip() + "\n")
            return 0
        sys.stdout.write(json.dumps({"rc": p.returncode, "err": _clean(se, 500), "tail": _clean(so[-600:], 600)}) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
