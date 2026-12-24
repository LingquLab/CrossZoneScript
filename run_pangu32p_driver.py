#!/usr/bin/env python3
"""Generic silent-SSH driver launching a single remote orchestrator for multi-node PanGu regression."""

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
import shutil
import signal
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path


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
        if idx == 0:
            argv = ["python3", "-B", "-"]
        else:
            argv = _ssh_argv(ip, ssh_port, "python3 -B -")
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


def _port_free(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("0.0.0.0", port))
            return True
        except OSError:
            return False


def _pick_free_port(start_port):
    for p in range(start_port, start_port + 50):
        if _port_free(p):
            return p
    raise RuntimeError(f"no free port near {start_port}")


def _parse_varint(buf, pos):
    val = 0
    shift = 0
    while True:
        b = buf[pos]
        pos += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, pos
        shift += 7


def _inspect_compact_v3(capture_dir: Path, world_size: int, step_every: int, train_iters: int):
    bin_stats = []
    clock_stats = []
    total_bytes = 0
    total_ops = 0
    bad_bins = []
    for r in range(world_size):
        rdir = capture_dir / f"rank{r}"
        bins = sorted(rdir.glob("hccl_probe.*.bin")) if rdir.is_dir() else []
        if len(bins) != 1:
            bad_bins.append({"rank": r, "count": len(bins)})
            continue
        bp = bins[0]
        raw = bp.read_bytes()
        sz = len(raw)
        total_bytes += sz
        magic = raw[:8].decode("ascii", "replace") if sz >= 8 else ""
        hdr_ver, hdr_len = struct.unpack_from("<HH", raw, 8) if sz >= 12 else (-1, -1)
        shift = None
        if sz >= 16:
            # Parse via official tilexr_straggler.hccl_probe_compact if available
            pass
        bin_stats.append({"rank": r, "file": bp.name, "size": sz, "magic": magic, "hdr_ver": hdr_ver, "hdr_len": hdr_len})
        cj = rdir / "clock.json"
        if cj.is_file():
            data = json.loads(cj.read_text(encoding="utf-8"))
            doms = data.get("domains", [])
            backends = sorted({d.get("backend") for d in doms if "backend" in d})
            transports = sorted({d.get("transport") for d in doms})
            clock_stats.append({
                "rank": r,
                "error_ns": data.get("error_ns"),
                "backends": backends,
                "transports": transports,
                "timings_ns": data.get("timings_ns", {}),
                "domain_count": len(doms),
                "domain_timings": [
                    {k: d.get(k) for k in ("level", "leader", "transport", "backend", "create_ns", "measure_ns", "destroy_ns")}
                    for d in doms
                ],
            })
    # Exact Compact v3 verification via bundled tilexr_straggler.hccl_probe_compact.read_compact
    compact_ok = 0
    shifts = set()
    closed_all = True
    dropped_total = 0
    sampled_out_total = 0
    compact_errs = []
    op_counts = {}
    try:
        from tilexr_straggler import hccl_probe_compact as hpc
        for r in range(world_size):
            rdir = capture_dir / f"rank{r}"
            bins = sorted(rdir.glob("hccl_probe.*.bin"))
            if len(bins) != 1:
                continue
            rk, sz_w, recs, st = hpc.read_compact(bins[0])
            compact_ok += 1
            shifts.add(st.get("time_shift"))
            if not st.get("closed"):
                closed_all = False
            dropped_total += int(st.get("dropped") or 0)
            sampled_out_total += int(st.get("sampled_out") or 0)
            total_ops += len(recs)
            if r == 0:
                for row in recs:
                    opn = str(row.get("op", "?"))
                    op_counts[opn] = op_counts.get(opn, 0) + 1
    except Exception as exc:
        compact_errs.append(str(exc)[:250])
        closed_all = False

    sampled_steps = max(1, train_iters // step_every)
    b_per_op = round(total_bytes / total_ops, 3) if total_ops else None
    kib_per_rank_step = round(total_bytes / world_size / sampled_steps / 1024.0, 3) if (world_size and sampled_steps) else None
    mib_per_step_32p = round(total_bytes / sampled_steps / (1024.0 * 1024.0), 4) if sampled_steps else None

    # Invoke official CLI analyze-hccl and export-perfetto
    rc_an, out_an, err_an = _run(
        ["tilexr-straggler", "analyze-hccl", str(capture_dir), "--minimum-ns", "10000", "--marker-noise-ns", "1000"],
        timeout=180,
    )
    pf_path = capture_dir.parent / f"{capture_dir.name}.perfetto.json"
    rc_pf, out_pf, err_pf = _run(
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

    # Aggregate clock metrics
    err_vals = [c["error_ns"] for c in clock_stats if isinstance(c.get("error_ns"), (int, float))]
    all_backends = sorted({b for c in clock_stats for b in c["backends"]})
    all_transports = sorted({t for c in clock_stats for t in c["transports"]})
    sample_timings = clock_stats[0]["timings_ns"] if clock_stats else {}
    return {
        "bin_count": len(bin_stats),
        "bad_bins": bad_bins[:5],
        "total_bytes": total_bytes,
        "total_ops": total_ops,
        "b_per_op": b_per_op,
        "kib_per_rank_per_sampled_step": kib_per_rank_step,
        "mib_per_sampled_step_32p": mib_per_step_32p,
        "rank0_op_counts": dict(sorted(op_counts.items(), key=lambda kv: -kv[1])[:10]),
        "compact_verified_count": compact_ok,
        "compact_shifts": sorted(x for x in shifts if x is not None),
        "compact_closed_all": closed_all,
        "compact_dropped_total": dropped_total,
        "compact_sampled_out_total": sampled_out_total,
        "compact_errs": compact_errs,
        "magics": sorted({b["magic"] for b in bin_stats}),
        "hdr_vers": sorted({b["hdr_ver"] for b in bin_stats}),
        "hdr_lens": sorted({b["hdr_len"] for b in bin_stats}),
        "bin_size_min": min((b["size"] for b in bin_stats), default=0),
        "bin_size_max": max((b["size"] for b in bin_stats), default=0),
        "clock_count": len(clock_stats),
        "clock_error_ns_min": min(err_vals) if err_vals else None,
        "clock_error_ns_median": sorted(err_vals)[len(err_vals)//2] if err_vals else None,
        "clock_error_ns_max": max(err_vals) if err_vals else None,
        "clock_backends": all_backends,
        "clock_transports": all_transports,
        "clock_rank0_timings_ns": sample_timings,
        "clock_rank0_domain_timings": clock_stats[0]["domain_timings"] if clock_stats else [],
        "analyze_rc": rc_an,
        "analyze_head": out_an[:1000],
        "analyze_tail": out_an[-1000:] if len(out_an) > 1000 else "",
        "analyze_err": err_an[:400],
        "perfetto_rc": rc_pf,
        "perfetto_valid": pf_valid,
        "perfetto_size": pf_size,
        "perfetto_events": pf_events,
        "perfetto_err": err_pf[:300],
        "sampled_steps_expected": sampled_steps,
    }


def _parse_pangu_losses(log_path: Path):
    losses = {}
    times_ms = []
    text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
    for line in text.splitlines():
        m_it = re.search(r"iteration\s+(\d+)\s*/\s*(\d+)", line)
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
    # Also capture TileXR log lines to verify TileXR::Log::Message::Write works in 0.2.6!
    txr_lines = [
        ln.strip()[:200]
        for ln in text.splitlines()
        if any(k in ln for k in ("TileXR", "tilexr", "RDMA", "hrn5", "IBV_DRIVERS", "clock"))
        and "FutureWarning" not in ln
    ]
    txr_native_lines = [
        ln.strip()[:220]
        for ln in text.splitlines()
        if any(k in ln for k in ("[TileXR", "hccl_probe", "rdma_ndr", "rdma_nda", "clock_session", "IBV_DRIVERS", "Host NDR", "libhrn5", "MTE", "straggler"))
        and "environ:" not in ln
        and "LD_PRELOAD" not in ln
    ]
    return {"losses": losses, "times_ms": times_ms, "txr_lines_count": len(txr_lines), "txr_lines_sample": txr_lines[:15], "txr_native_count": len(txr_native_lines), "txr_native_sample": txr_native_lines[:15], "tail": text[-800:]}


def _run_round(cfg, tag, enable_tilexr, train_iters, step_every, master_port, base_dir: Path):
    worker_ips = cfg["worker_ips"]
    ssh_port = cfg["worker_ssh_port"]
    psrc = cfg["pangu_source"]
    rt_path = cfg["rank_table_32p"]
    master_addr = worker_ips[0]
    run_dir = base_dir / tag
    log_dir = run_dir / "logs"
    cap_dir = run_dir / "capture"
    log_dir.mkdir(parents=True, exist_ok=True)
    if enable_tilexr:
        # Must NOT pre-create rank subdirs; keep capture_dir completely fresh/empty
        if cap_dir.exists():
            shutil.rmtree(cap_dir)

    # Query exact bundled probe-lib path on worker-0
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

    env_unset = [
        "IBV_DRIVERS", "RDMAV_DRIVERS", "TILEXR_RDMA_MODE", "TILEXR_RDMA_FALLBACK_NDR",
        "TILEXR_RDMA_DEVICE", "TILEXR_RDMA_PORT", "TILEXR_RDMA_GID_INDEX", "TILEXR_RDMA_DB_MODE",
        "TILEXR_RDMA_DMA_MODE", "TILEXR_CLOCK_INTER_POD_BACKEND", "TILEXR_CLOCK_TRANSPORT",
        "TILEXR_COMM_ID", "TILEXR_IPC_PID_MODE", "TILEXR_CLOCK_DRIFT_TRACK",
        "TILEXR_CLOCK_DRIFT_WINDOW_US", "TILEXR_HCCL_PROBE_EVERY",
        "TILEXR_HCCL_PROBE_TIME_SHIFT", "TILEXR_HCCL_PROBE_FORMAT",
        "TILEXR_HCCL_PROBE_STEP_EVERY", "PANGU_TILEXR_CAPTURE_DIR",
    ]
    if not enable_tilexr and not cfg.get("_force_preload"):
        env_unset.append("LD_PRELOAD")

    # Capture worker-0 container Ascend runtime env (sshd strips container LD_LIBRARY_PATH on peers!)
    ascend_keys = (
        "LD_LIBRARY_PATH", "ASCEND_HOME_PATH", "ASCEND_TOOLKIT_HOME",
        "ASCEND_OPP_PATH", "ASCEND_CUSTOM_OPP_PATH", "ATB_HOME_PATH",
        "ASCEND_AICPU_PATH", "TOOLCHAIN_HOME", "PATH",
    )
    import shlex
    inh = cfg.get("inherited_env") or {}
    ascend_exports = [
        f"export {k}={shlex.quote(inh.get(k) or os.environ[k])}"
        for k in ascend_keys
        if (inh.get(k) or os.environ.get(k))
    ]
    # Preserve container PYTHONPATH (e.g., /usr/local/Ascend/cann-*/python/site-packages for cann_ops_nn!)
    base_pypath = inh.get("PYTHONPATH") or os.environ.get("PYTHONPATH", "")
    full_pypath = f"{psrc}:{base_pypath}" if base_pypath else f"{psrc}"

    import threading
    abort_evt = threading.Event()
    active_procs = {}
    procs_lock = threading.Lock()

    def launch_one(item):
        node_rank, ip = item
        log_file = log_dir / f"node{node_rank}.log"
        local_tmp = cfg["local_tmp_root"]
        plog_dir = f"{local_tmp}/plog/{base_dir.name}_{tag}/n{node_rank}"
        pycache_dir = f"{local_tmp}/pycache/{base_dir.name}_{tag}/n{node_rank}"
        launch_py = f"{local_tmp}/launch_omni_{base_dir.name}_{tag}_n{node_rank}.py"
        shell_lines = [
            "set -uo pipefail",
            f"mkdir -p {plog_dir!r} {pycache_dir!r} {str(log_dir)!r}",
            "source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || true",
            *ascend_exports,
            f"cd {psrc!r}",
            *[f"unset {k} || true" for k in env_unset],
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
            "import cann_ops_nn  # noqa: F401 - register torch.ops.cann_ops_nn.swiglu_group",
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
        if enable_tilexr or cfg.get("_force_preload"):
            shell_lines.append(f"export LD_PRELOAD={plib!r}")
        shell_lines.append("env | grep -E '^(LD_PRELOAD|TILEXR_|IBV_|RDMAV_|PANGU_TILEXR_)' | sort > " + shlex.quote(str(log_dir / f"env{node_rank}.txt")) + " || true")
        arg_str = " ".join(shlex.quote(str(x)) for x in extra_args)
        cmd = (
            f"torchrun --nnodes={len(worker_ips)} --nproc_per_node=8 "
            f"--node_rank={node_rank} --master_addr={master_addr} --master_port={master_port} "
            f"{shlex.quote(launch_py)} {arg_str} >{shlex.quote(str(log_file))} 2>&1"
        )
        shell_lines.append(cmd)
        shell_lines.append("RC=$?")
        shell_lines.append("echo \"__NODE_RC=$RC\"")
        shell_lines.append("exit $RC")
        script = "\n".join(shell_lines) + "\n"
        t0 = time.monotonic()
        argv = ["bash", "-s"] if node_rank == 0 else _ssh_argv(ip, ssh_port, "bash -s")
        proc = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        with procs_lock:
            active_procs[node_rank] = proc
        proc.stdin.write(script)
        proc.stdin.close()
        deadline = t0 + cfg.get("round_timeout", 900)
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
            so, se = proc.communicate(timeout=5)
        except Exception:
            so, se = "", ""
        with procs_lock:
            active_procs.pop(node_rank, None)
        if rc_raw == 0:
            rc_raw = proc.returncode if proc.returncode is not None else -1
        dt = time.monotonic() - t0
        m = re.search(r"__NODE_RC=(\d+)", so or "")
        rc = int(m.group(1)) if m else rc_raw
        if rc != 0:
            abort_evt.set()
        return str(node_rank), {"ip": ip, "rc": rc, "wall_s": round(dt, 2), "log": str(log_file)}

    t_start = time.monotonic()
    nodes = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(worker_ips)) as ex:
        for k, v in ex.map(launch_one, list(enumerate(worker_ips))):
            nodes[k] = v
    total_wall = round(time.monotonic() - t_start, 2)

    # Parse rank-0 / last-stage losses (check all node logs because PP last stage prints loss)
    merged_losses = {}
    merged_times = []
    all_txr_count = 0
    sample_txr = []
    all_native_count = 0
    sample_native = []
    tails = {}
    has_child_err = False
    for k, info in sorted(nodes.items()):
        parsed = _parse_pangu_losses(Path(info["log"]))
        log_txt = Path(info["log"]).read_text(encoding="utf-8", errors="replace") if Path(info["log"]).is_file() else ""
        if "ChildFailedError" in log_txt or "ERR99999" in log_txt:
            has_child_err = True
        if parsed["losses"] and not merged_losses:
            merged_losses = parsed["losses"]
        if parsed["times_ms"] and not merged_times:
            merged_times = parsed["times_ms"]
        all_txr_count += parsed["txr_lines_count"]
        if not sample_txr and parsed["txr_lines_sample"]:
            sample_txr = parsed["txr_lines_sample"]
        all_native_count += parsed["txr_native_count"]
        if not sample_native and parsed["txr_native_sample"]:
            sample_native = parsed["txr_native_sample"]
        if info["rc"] != 0 or "ChildFailedError" in log_txt:
            lines = log_txt.splitlines()
            errs = [ln.strip()[:220] for ln in lines if any(x in ln for x in ("AssertionError", "ValueError", "RuntimeError", "KeyError", "TypeError", "FileNotFoundError", "AttributeError", "NotImplementedError", "ModuleNotFoundError"))]
            tails[k] = (" | ".join(errs[:6]) + " || " + parsed["tail"][-400:]) if errs else parsed["tail"][-600:]

    all_ok = all(v["rc"] == 0 for v in nodes.values()) and not has_child_err
    env0_p = log_dir / "env0.txt"
    env0_txt = env0_p.read_text(encoding="utf-8", errors="replace").strip() if env0_p.is_file() else ""
    res = {
        "tag": tag,
        "enable_tilexr": enable_tilexr,
        "master_port": master_port,
        "all_ok": all_ok,
        "env_audit_node0": env0_txt.splitlines()[:20],
        "wall_s": total_wall,
        "nodes": nodes,
        "loss_count": len(merged_losses),
        "losses": merged_losses,
        "times_count": len(merged_times),
        "_raw_times": merged_times if cfg["mode"] == "ablation" else [],
        "times_all_ms_mean": round(sum(t for _, t in merged_times) / len(merged_times), 3) if merged_times else None,
        "times_steady_ms_mean": round(sum(t for it, t in merged_times if it > 5) / len([1 for it, _ in merged_times if it > 5]), 3) if any(it > 5 for it, _ in merged_times) else None,
        "txr_log_lines_total": all_txr_count,
        "txr_log_sample": sample_txr[:12],
        "txr_native_count": all_native_count,
        "txr_native_sample": sample_native[:12],
        "fail_tails": tails,
    }
    if enable_tilexr and all_ok:
        res["capture"] = _inspect_compact_v3(cap_dir, len(worker_ips) * 8, step_every, train_iters)
    return res


def main():
    cfg = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    for _k in ("PATH", "LD_LIBRARY_PATH", "PYTHONPATH"):
        _v = (cfg.get("inherited_env") or {}).get(_k)
        if _v:
            os.environ[_k] = _v
    base_dir = Path(cfg["run_root"])
    base_dir.mkdir(parents=True, exist_ok=True)
    result = {"mode": cfg["mode"], "run_root": str(base_dir)}

    # 0. Clean only our own lingering pretrain_omni/launch_omni PIDs (never touch others' jobs!)
    if cfg.get("clean_self_first", False):
        kill_code = (
            "import os, signal, time\n"
            "me = os.getpid()\n"
            "pids = []\n"
            "for pid in os.listdir('/proc'):\n"
            "    if not pid.isdigit() or int(pid) == me:\n"
            "        continue\n"
            "    try:\n"
            "        c = open(f'/proc/{pid}/cmdline','rb').read().replace(b'\\x00', b' ').decode('utf-8','replace')\n"
            "    except OSError:\n"
            "        continue\n"
            f"    if 'PanGu.entrypoints.pretrain_omni' in c or 'launch_omni_' in c or ('torchrun' in c and {cfg['local_tmp_root']!r} in c):\n"
            "        try:\n"
            "            os.kill(int(pid), signal.SIGKILL); pids.append(int(pid))\n"
            "        except OSError:\n"
            "            pass\n"
            "if pids:\n"
            "    time.sleep(2.0)\n"
            "print(pids)\n"
        )
        for idx, ip in enumerate(cfg["worker_ips"]):
            av = ["python3", "-B", "-"] if idx == 0 else _ssh_argv(ip, cfg["worker_ssh_port"], "python3 -B -")
            subprocess.run(av, input=kill_code, capture_output=True, text=True, timeout=15)

    # 1. Pre-flight idle check across all workers FIRST (never touch pip on busy nodes)
    pre = _worker_idle_and_procs(cfg["worker_ips"], cfg["worker_ssh_port"])
    result["pre_check"] = pre
    if not all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") for v in pre.values()):
        result["aborted"] = "workers_not_idle"
        print("BEGIN_DRV_JSON")
        print(json.dumps(result, ensure_ascii=True, separators=(",", ":")))
        print("END_DRV_JSON")
        return 1

    # 1b. Dynamic ranktable slice & wheel check on confirmed-idle workers
    if cfg.get("worker_indices"):
        w_idxs = [int(i) for i in cfg["worker_indices"]]
        rt_src = Path("/user/config/jobstart_hccl.json")
        tbl = json.loads(rt_src.read_bytes())
        by_rank = {int(str(d["rank_id"])): d for d in tbl.get("rank_list", [])}
        rl_sub = []
        new_rid = 0
        for wi in w_idxs:
            for dev_i in range(8):
                orig = dict(by_rank[wi * 8 + dev_i])
                orig["rank_id"] = str(new_rid)
                rl_sub.append(orig)
                new_rid += 1
        rt_sub = dict(tbl)
        rt_sub["rank_count"] = str(len(rl_sub))
        rt_sub["rank_list"] = rl_sub
        rt_dst = base_dir / "jobstart_hccl_sub.json"
        rt_dst.write_text(json.dumps(rt_sub), encoding="utf-8")
        cfg["rank_table_32p"] = str(rt_dst)
        result["sliced_rt"] = {"path": str(rt_dst), "worker_indices": w_idxs, "rank_count": len(rl_sub)}

    if cfg.get("wheel_path"):
        whl_p = cfg["wheel_path"]
        inst_code = (
            "import importlib.metadata as md, subprocess, sys\n"
            "try:\n"
            "  v = md.version('tilexr-straggler')\n"
            "except Exception:\n"
            "  v = ''\n"
            "if v != '0.2.6':\n"
            f"  subprocess.run([sys.executable, '-m', 'pip', 'install', '--no-deps', '--force-reinstall', {whl_p!r}], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
            "  v = md.version('tilexr-straggler')\n"
            "print('BEGIN_V'); print(v); print('END_V')\n"
        )
        def ensure_whl(item):
            idx, ip = item
            av = ["python3", "-B", "-"] if idx == 0 else _ssh_argv(ip, cfg["worker_ssh_port"], "python3 -B -")
            p = subprocess.run(av, input=inst_code, capture_output=True, text=True, timeout=60)
            so = (p.stdout or "").replace("\r", "")
            v = so.split("BEGIN_V", 1)[1].split("END_V", 1)[0].strip() if "BEGIN_V" in so and "END_V" in so else f"rc={p.returncode}"
            return str(idx), v
        whl_chk = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(cfg["worker_ips"])) as ex:
            for k, v in ex.map(ensure_whl, list(enumerate(cfg["worker_ips"]))):
                whl_chk[k] = v
        result["wheel_check"] = whl_chk

    # 1c. Optional deterministic synthetic MR dataset build (1D int32 length seq_len+1)
    if cfg.get("build_mr_data"):
        md = cfg["build_mr_data"]
        mdir = Path(md["data_dir"])
        mdir.mkdir(parents=True, exist_ok=True)
        prefix = mdir / "data_rank_0_step_0"
        if not (Path(str(prefix) + ".bin").is_file() and Path(str(prefix) + ".idx").is_file()) or md.get("force", False):
            sys.path.insert(0, cfg["pangu_source"])
            import numpy as np
            import torch
            try:
                from PanGu.data_pipeline.core.pangu_indexed_dataset import IndexedDataset, IndexedDatasetBuilder, get_bin_path, get_idx_path
            except Exception:
                from PanGu.data_pipeline.core.indexed_dataset import IndexedDataset, IndexedDatasetBuilder, get_bin_path, get_idx_path
            for old in list(mdir.iterdir()):
                if old.is_file() and old.name.startswith("data_rank_0_step_0"):
                    old.unlink()
            rng = np.random.default_rng(20261224)
            n_docs = int(md.get("n_docs", 4096))
            doc_len = int(md.get("doc_len", 1025))
            vocab = int(md.get("vocab", 32000))
            b = IndexedDatasetBuilder(get_bin_path(str(prefix)), dtype=np.int32, multimodal=False)
            for _ in range(n_docs):
                ids = rng.integers(1, vocab, size=(doc_len,), dtype=np.int32)
                b.add_item(torch.from_numpy(ids))
                b.end_document()
            b.finalize(get_idx_path(str(prefix)))
            ds_chk = IndexedDataset(path_prefix=str(prefix), mmap=True)
            result["mr_data_built"] = {
                "prefix": str(prefix),
                "ds_len": len(ds_chk),
                "item0_len": int(len(ds_chk[0])),
                "bin_size": Path(get_bin_path(str(prefix))).stat().st_size,
            }
        else:
            result["mr_data_built"] = {"prefix": str(prefix), "reused": True}

    # 2. Optional dry-run arg parse test on worker-0 when smoke mode
    if cfg.get("check_args_first", False):
        psrc = cfg["pangu_source"]
        test_code = (
            "import cann_ops_nn, sys\n"
            f"sys.path.insert(0, {psrc!r})\n"
            "import PanGu.entrypoints.pretrain_omni as m\n"
            "from PanGu.utils.arguments.arguments import parse_args\n"
            f"sys.argv = ['pretrain_omni'] + {cfg['pangu_args']!r} + ['--train-iters', '10', '--enable-tilexr', '--tilexr-capture-dir', '/tmp/txr_dry', '--tilexr-probe-step-every', '1']\n"
            "args = parse_args()\n"
            "print('PARSE_OK', args.train_iters, args.tilexr_enabled, args.tokenizer_type, args.mock_data)\n"
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = psrc
        env.setdefault("RANK", "0")
        env.setdefault("WORLD_SIZE", str(len(cfg["worker_ips"]) * 8))
        env.setdefault("LOCAL_RANK", "0")
        rc, so, se = _run(["python3", "-B", "-c", test_code], timeout=60, env=env, cwd=psrc)
        result["arg_check"] = {"rc": rc, "out": so[-400:], "err": se[-1200:]}
        if rc != 0:
            result["aborted"] = "arg_parse_failed"
            print("BEGIN_DRV_JSON")
            print(json.dumps(result, ensure_ascii=True, separators=(",", ":")))
            print("END_DRV_JSON")
            return 1

    # 3. Execute requested rounds
    rounds = []
    port_cursor = int(cfg.get("base_master_port", 29610))
    if cfg["mode"] == "smoke":
        p = _pick_free_port(port_cursor)
        rounds.append(_run_round(cfg, "smoke_C", True, cfg["smoke_iters"], cfg["smoke_step_every"], p, base_dir))
    elif cfg["mode"] == "full":
        for tag, en in (("A1", False), ("C", True), ("A2", False)):
            p = _pick_free_port(port_cursor)
            port_cursor = p + 7
            rres = _run_round(cfg, tag, en, cfg["full_iters"], cfg["full_step_every"], p, base_dir)
            rounds.append(rres)
            if not rres["all_ok"]:
                result["aborted"] = f"round_{tag}_failed"
                break
    elif cfg["mode"] == "ablation":
        seq = cfg.get("ablation_seq") or [
            ("A1", False, False),
            ("C1", True, True),
            ("P_off", False, True),
            ("A2", False, False),
            ("C2", True, True),
        ]
        # Allow independent preload toggle via cfg override
        for tag, en_txr, use_preload in seq:
            p = _pick_free_port(port_cursor)
            port_cursor = p + 7
            # _run_round sets LD_PRELOAD iff enable_tilexr; support preload-only via env patch
            if en_txr or not use_preload:
                rres = _run_round(cfg, tag, en_txr, cfg["full_iters"], cfg["full_step_every"], p, base_dir)
            else:
                # Temporarily run disabled PanGu with LD_PRELOAD set by using custom wrapper flag
                cfg["_force_preload"] = True
                try:
                    rres = _run_round(cfg, tag, False, cfg["full_iters"], cfg["full_step_every"], p, base_dir)
                finally:
                    cfg.pop("_force_preload", None)
            rounds.append(rres)
            if not rres["all_ok"]:
                result["aborted"] = f"round_{tag}_failed"
                break
    result["rounds"] = rounds

    # Compute A1 vs C vs A2 loss diff and symmetric overhead when full mode completed
    if cfg["mode"] == "full" and len(rounds) == 3 and all(r["all_ok"] for r in rounds):
        a1, c, a2 = rounds
        keys = sorted(set(a1["losses"]) | set(c["losses"]) | set(a2["losses"]))
        mismatches = []
        for k in keys:
            v1, vc, v2 = a1["losses"].get(k), c["losses"].get(k), a2["losses"].get(k)
            if not (v1 == vc == v2):
                mismatches.append({"step": k, "A1": v1, "C": vc, "A2": v2})
        sym_all = None
        if a1["times_all_ms_mean"] and a2["times_all_ms_mean"] and c["times_all_ms_mean"]:
            base = 0.5 * (a1["times_all_ms_mean"] + a2["times_all_ms_mean"])
            sym_all = round((c["times_all_ms_mean"] - base) / base * 100.0, 4)
        sym_steady = None
        if a1["times_steady_ms_mean"] and a2["times_steady_ms_mean"] and c["times_steady_ms_mean"]:
            base = 0.5 * (a1["times_steady_ms_mean"] + a2["times_steady_ms_mean"])
            sym_steady = round((c["times_steady_ms_mean"] - base) / base * 100.0, 4)
        result["comparison"] = {
            "loss_steps_compared": len(keys),
            "loss_mismatch_count": len(mismatches),
            "loss_mismatches_sample": mismatches[:10],
            "overhead_all_pct": sym_all,
            "overhead_steady_pct": sym_steady,
        }

    # Compute ablation summary when mode == "ablation"
    if cfg["mode"] == "ablation" and rounds:
        import statistics as _st
        def _ms_info(r, pred):
            vals = [t for it, t in r.get("_raw_times", []) if pred(it)]
            if not vals:
                return None
            return {"n": len(vals), "mean": round(_st.mean(vals), 3), "median": round(_st.median(vals), 3), "stdev": round(_st.stdev(vals), 3) if len(vals) > 1 else 0.0}
        ab = {}
        ev = int(cfg["full_step_every"])
        for r in rounds:
            ab[r["tag"]] = {
                "all_ok": r["all_ok"],
                "wall_s": r["wall_s"],
                "env0": r["env_audit_node0"],
                "all": _ms_info(r, lambda k: True),
                "steady_gt5": _ms_info(r, lambda k: k > 5),
                "sampled": _ms_info(r, lambda k: k > 5 and k % ev == 0),
                "nonsampled": _ms_info(r, lambda k: k > 5 and k % ev != 0),
                "loss_count": r["loss_count"],
                "losses_match_A1": (r["losses"] == rounds[0]["losses"]),
                "loss_mismatches_vs_A1": sum(1 for k in set(r["losses"]) | set(rounds[0]["losses"]) if r["losses"].get(k) != rounds[0]["losses"].get(k)),
            }
        # Strip huge raw losses dicts from rounds in ablation mode to keep JSON < 12KB
        for r in rounds:
            r.pop("losses", None)
            r.pop("_raw_times", None)
            r.pop("txr_log_sample", None)
            if "capture" in r:
                ah = r["capture"].pop("analyze_head", "")
                r["capture"]["analyze_status"] = "complete" if '"status": "complete"' in ah else "other"
                r["capture"].pop("analyze_tail", None)
        # Paired symmetric overheads
        def _pct(num, den_list):
            if not (num and all(den_list)):
                return None
            b = sum(den_list) / len(den_list)
            return round((num - b) / b * 100.0, 4)
        a_means = [ab[t]["steady_gt5"]["mean"] for t in ("A1", "A2") if t in ab and ab[t]["steady_gt5"]]
        c_means = [ab[t]["steady_gt5"]["mean"] for t in ("C1", "C2") if t in ab and ab[t]["steady_gt5"]]
        p_means = [ab[t]["steady_gt5"]["mean"] for t in ("P_off",) if t in ab and ab[t]["steady_gt5"]]
        a_meds = [ab[t]["steady_gt5"]["median"] for t in ("A1", "A2") if t in ab and ab[t]["steady_gt5"]]
        c_meds = [ab[t]["steady_gt5"]["median"] for t in ("C1", "C2") if t in ab and ab[t]["steady_gt5"]]
        p_meds = [ab[t]["steady_gt5"]["median"] for t in ("P_off",) if t in ab and ab[t]["steady_gt5"]]
        result["ablation"] = {
            "per_round": ab,
            "C_vs_A_mean_pct": _pct(sum(c_means)/len(c_means) if c_means else None, a_means),
            "C_vs_A_median_pct": _pct(sum(c_meds)/len(c_meds) if c_meds else None, a_meds),
            "Poff_vs_A_mean_pct": _pct(p_means[0] if p_means else None, a_means),
            "Poff_vs_A_median_pct": _pct(p_meds[0] if p_meds else None, a_meds),
            "C1_vs_A1A2_mean_pct": _pct(ab.get("C1", {}).get("steady_gt5", {}).get("mean") if ab.get("C1", {}).get("steady_gt5") else None, a_means),
        }

    # 4. Post-run cleanup verification (/proc leftover check)
    if any(not r["all_ok"] for r in rounds):
        time.sleep(5.0)
    post = _worker_idle_and_procs(cfg["worker_ips"], cfg["worker_ssh_port"])
    result["post_check"] = post
    (base_dir / "summary.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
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
            "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=10",
            "-o", "LogLevel=ERROR",
            f"{args.get('entry_user', 'root')}@{args['entry_host']}",
        ]
        # Upload remote driver and config JSON in ONE silent SSH call and run it!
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
            "    cfg_p.write_text(json.dumps(cfg), encoding='utf-8')\n"
            "    if chosen[0][0] == 0:\n"
            "        p = subprocess.run([sys.executable, '-B', str(drv), str(cfg_p)], capture_output=False)\n"
            "    else:\n"
            "        m_ip = chosen[0][1]\n"
            "        py_bin = sys.executable\n"
            "        av = ['ssh','-F','none','-T','-i','/root/.ssh/id_rsa','-p',str(wport),'-o','StrictHostKeyChecking=no','-o','UserKnownHostsFile=/dev/null','-o','BatchMode=yes','-o','ConnectTimeout=15','-o','ServerAliveInterval=30','-o','ServerAliveCountMax=20','-o','LogLevel=ERROR',f'root@{m_ip}',f'{py_bin} -B {str(drv)!r} {str(cfg_p)!r}']\n"
            "        p = subprocess.run(av, capture_output=False)\n"
            "    sys.exit(p.returncode)\n"
            "else:\n"
            "    cfg_p.write_text(json.dumps(cfg), encoding='utf-8')\n"
            "    p = subprocess.run([sys.executable, '-B', str(drv), str(cfg_p)], capture_output=False)\n"
            "    sys.exit(p.returncode)\n"
        )
        p = subprocess.run(
            base + ["python3 -B -"],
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
        sys.stderr.write(json.dumps({"rc": p.returncode, "err": _clean(se, 500), "tail": _clean(so[-600:], 600)}) + "\n")
        return 1
    except Exception as exc:
        sys.stderr.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
