#!/usr/bin/env python3
"""Non-invasive sub-stage timing localization for v0.2.8 host_tar 5.4-5.6s segment close pause."""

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

# Injected into launch_omni_*.py BEFORE PanGu / training_session imports.
# Does NOT modify any installed package or source file on disk.
MONKEY_PATCH_SRC = r'''
import atexit as _txr_atexit
import json as _txr_json
import os as _txr_os
from pathlib import Path as _txr_Path
import tarfile as _txr_tarfile
import threading as _txr_threading
import time as _txr_time
import tilexr_straggler.segments as _txr_sg

_TXR_LOG_DIR = _txr_Path(_txr_os.environ["TXR_PROBE_LOG_DIR"])
_TXR_DISABLE_POOL = _txr_os.environ.get("TXR_PROBE_DISABLE_POOL") == "1"
_TXR_CLOSE_RECS = []
_TXR_SUM_RECS = []
_TXR_REC_LOCK = _txr_threading.Lock()
_TXR_META = {"rank": None, "host_index": None, "is_leader": False}
_TXR_FLUSHED = {"done": False}

_txr_orig_init = _txr_sg.Segments.__init__
_txr_orig_shutdown = _txr_sg.Segments.shutdown
_txr_orig_write_sum = _txr_sg._write_node_summary


def _txr_flush():
    with _TXR_REC_LOCK:
        if _TXR_FLUSHED["done"] and not _TXR_CLOSE_RECS and not _TXR_SUM_RECS:
            return
        r = _TXR_META["rank"]
        if r is None:
            return
        _TXR_LOG_DIR.mkdir(parents=True, exist_ok=True)
        if _TXR_CLOSE_RECS:
            p = _TXR_LOG_DIR / f"rank{r}.jsonl"
            with p.open("a", encoding="utf-8") as fh:
                for rec in _TXR_CLOSE_RECS:
                    fh.write(_txr_json.dumps(rec) + "\n")
            _TXR_CLOSE_RECS.clear()
        if _TXR_SUM_RECS:
            hi = _TXR_META["host_index"]
            sp = _TXR_LOG_DIR / f"summary_h{hi}_r{r}.jsonl"
            with sp.open("a", encoding="utf-8") as fh:
                for rec in _TXR_SUM_RECS:
                    fh.write(_txr_json.dumps(rec) + "\n")
            _TXR_SUM_RECS.clear()
        _TXR_FLUSHED["done"] = True


_txr_atexit.register(_txr_flush)


def _txr_wrapped_write_sum(tar_path, summary_path, **kwargs):
    t0_s = _txr_time.monotonic()
    t0 = _txr_time.monotonic_ns()
    err = None
    try:
        return _txr_orig_write_sum(tar_path, summary_path, **kwargs)
    except Exception as exc:
        err = f"{type(exc).__name__}:{exc}"[:160]
        raise
    finally:
        t1 = _txr_time.monotonic_ns()
        t1_s = _txr_time.monotonic()
        with _TXR_REC_LOCK:
            _TXR_SUM_RECS.append({
                "seg": kwargs.get("segment_number"),
                "host_index": kwargs.get("host_index"),
                "rank": _TXR_META["rank"],
                "start_mono_s": round(t0_s, 6),
                "end_mono_s": round(t1_s, 6),
                "dur_ms": round((t1 - t0) / 1e6, 3),
                "tar": str(tar_path).split("/")[-1],
                "err": err,
            })


def _txr_wrapped_init(self, window, gather, topology, length, keep, rotate, *, bundle_tar=True):
    _txr_orig_init(self, window, gather, topology, length, keep, rotate, bundle_tar=bundle_tar)
    _TXR_META["rank"] = window.rank
    _TXR_META["host_index"] = self._host_index
    _TXR_META["is_leader"] = (window.rank == self._host_leader)
    if _TXR_DISABLE_POOL and self._summary_pool is not None:
        self._summary_pool.shutdown(wait=False)
        self._summary_pool = None


def _txr_wrapped_shutdown(self):
    t0 = _txr_time.monotonic_ns()
    try:
        return _txr_orig_shutdown(self)
    finally:
        dur = round((_txr_time.monotonic_ns() - t0) / 1e6, 3)
        with _TXR_REC_LOCK:
            _TXR_CLOSE_RECS.append({
                "kind": "shutdown",
                "rank": self.window.rank,
                "host_index": self._host_index,
                "is_leader": (self.window.rank == self._host_leader),
                "t_shutdown_ms": dur,
            })
        _txr_flush()


def _txr_wrapped_close(self, *, cmd_id=None):
    if not self.steps:
        return None
    started_s = _txr_time.monotonic()
    started = _txr_time.monotonic_ns()
    w = self.window
    seg_number = self.number
    seg_steps = list(self.steps)
    target = self.root / f"{seg_number:08d}"
    seg_clock = self._segment_clock_info()
    sampling_cfg = seg_clock.get("sampling")
    phase = ("segment", seg_number, tuple(seg_steps), cmd_id)
    is_leader = (w.rank == self._host_leader)

    rec = {
        "kind": "close",
        "rank": w.rank,
        "host_index": self._host_index,
        "is_leader": is_leader,
        "seg": seg_number,
        "steps": seg_steps,
        "cmd_id": cmd_id,
        "bundle_tar": self.bundle_tar,
        "pool_on": (self._summary_pool is not None),
        "close_start_mono_s": round(started_s, 6),
        "t_mkdir": 0.0,
        "t_rotate": 0.0,
        "t_clock": 0.0,
        "t_stat": 0.0,
        "t_write_local": 0.0,
        "t_ex_seg": 0.0,
        "t_tar_open": 0.0,
        "t_tar_add": 0.0,
        "t_tar_close": 0.0,
        "t_tar_replace": 0.0,
        "t_tar": 0.0,
        "t_unlink_rmdir": 0.0,
        "t_tar_stat": 0.0,
        "t_submit": 0.0,
        "t_bundle_local": 0.0,
        "t_ex_bun": 0.0,
        "t_pub_local": 0.0,
        "t_pub": 0.0,
        "t_finish_sum": 0.0,
        "t_ex_exp_local": 0.0,
        "t_ex_exp": 0.0,
        "t_old_rmdir": 0.0,
        "t_total": 0.0,
        "max_add_rank": None,
        "max_add_ms": 0.0,
        "add_by_rank": None,
        "bundle_start_mono_s": None,
        "bundle_end_mono_s": None,
        "tar_bytes": 0,
    }

    def write():
        tw0 = _txr_time.monotonic_ns()
        folder = target / f"rank{w.rank}"
        a = _txr_time.monotonic_ns()
        folder.mkdir(parents=True, exist_ok=True)
        b = _txr_time.monotonic_ns()
        rec["t_mkdir"] = round((b - a) / 1e6, 3)
        path = folder / "hccl_probe.global.segment.bin"
        a = _txr_time.monotonic_ns()
        rc_rot = self.rotate(w._global, _txr_os.fsencode(path))
        b = _txr_time.monotonic_ns()
        rec["t_rotate"] = round((b - a) / 1e6, 3)
        if rc_rot:
            raise RuntimeError("rotate_failed")
        a = _txr_time.monotonic_ns()
        self._write_segment_clock(folder, seg_clock)
        b = _txr_time.monotonic_ns()
        rec["t_clock"] = round((b - a) / 1e6, 3)
        a = _txr_time.monotonic_ns()
        st = (path.stat().st_size, (folder / "clock.json").stat().st_size)
        b = _txr_time.monotonic_ns()
        rec["t_stat"] = round((b - a) / 1e6, 3)
        rec["t_write_local"] = round((b - tw0) / 1e6, 3)
        return st

    te0 = _txr_time.monotonic_ns()
    evidence = _txr_sg.exchange(self.gather, w.rank, w.world_size, phase, write)
    rec["t_ex_seg"] = round((_txr_time.monotonic_ns() - te0) / 1e6, 3)

    bundles = []
    if self.bundle_tar:
        def bundle():
            if not is_leader:
                return None
            rec["bundle_start_mono_s"] = round(_txr_time.monotonic(), 6)
            tb0 = _txr_time.monotonic_ns()
            tar_name = f"host_{self._host_index:05d}.tar"
            summary_name = f"host_{self._host_index:05d}.node_summary.json"
            tar_path = target / tar_name
            partial_tar = target / f"{tar_name}.partial"

            def _anonymize_tarinfo(info):
                info.uid = 0
                info.gid = 0
                info.uname = ""
                info.gname = ""
                return info

            t_tar0 = _txr_time.monotonic_ns()
            archive = _txr_tarfile.open(partial_tar, mode="w", format=_txr_tarfile.USTAR_FORMAT)
            t_open1 = _txr_time.monotonic_ns()
            rec["t_tar_open"] = round((t_open1 - t_tar0) / 1e6, 3)
            add_sum = 0
            add_map = {}
            max_add_ns = -1
            max_add_r = None
            try:
                for r in self._host_ranks:
                    rdir = target / f"rank{r}"
                    ta0 = _txr_time.monotonic_ns()
                    archive.add(
                        rdir / "hccl_probe.global.segment.bin",
                        arcname=f"rank{r}/hccl_probe.global.segment.bin",
                        filter=_anonymize_tarinfo,
                    )
                    archive.add(
                        rdir / "clock.json",
                        arcname=f"rank{r}/clock.json",
                        filter=_anonymize_tarinfo,
                    )
                    dt_a = _txr_time.monotonic_ns() - ta0
                    add_sum += dt_a
                    add_map[str(r)] = round(dt_a / 1e6, 3)
                    if dt_a > max_add_ns:
                        max_add_ns = dt_a
                        max_add_r = r
            finally:
                tc0 = _txr_time.monotonic_ns()
                archive.close()
                tc1 = _txr_time.monotonic_ns()
            rec["t_tar_add"] = round(add_sum / 1e6, 3)
            rec["t_tar_close"] = round((tc1 - tc0) / 1e6, 3)
            rec["add_by_rank"] = add_map
            rec["max_add_rank"] = max_add_r
            rec["max_add_ms"] = round(max_add_ns / 1e6, 3) if max_add_ns >= 0 else 0.0

            tr0 = _txr_time.monotonic_ns()
            _txr_os.replace(partial_tar, tar_path)
            tr1 = _txr_time.monotonic_ns()
            rec["t_tar_replace"] = round((tr1 - tr0) / 1e6, 3)
            rec["t_tar"] = round((tr1 - t_tar0) / 1e6, 3)

            tu0 = _txr_time.monotonic_ns()
            for r in self._host_ranks:
                rdir = target / f"rank{r}"
                (rdir / "hccl_probe.global.segment.bin").unlink(missing_ok=True)
                (rdir / "clock.json").unlink(missing_ok=True)
                try:
                    rdir.rmdir()
                except OSError:
                    pass
            tu1 = _txr_time.monotonic_ns()
            rec["t_unlink_rmdir"] = round((tu1 - tu0) / 1e6, 3)

            ts0 = _txr_time.monotonic_ns()
            tar_bytes = tar_path.stat().st_size
            ts1 = _txr_time.monotonic_ns()
            rec["t_tar_stat"] = round((ts1 - ts0) / 1e6, 3)
            rec["tar_bytes"] = tar_bytes

            if self._summary_pool is not None:
                tp0 = _txr_time.monotonic_ns()
                self._summary_futures[target] = self._summary_pool.submit(
                    _txr_sg._write_node_summary,
                    tar_path,
                    target / summary_name,
                    identity=w._clock_info["identity"],
                    segment_number=seg_number,
                    host=self._host,
                    host_index=self._host_index,
                    host_ranks=list(self._host_ranks),
                    steps=seg_steps,
                    sampling=sampling_cfg,
                )
                rec["t_submit"] = round((_txr_time.monotonic_ns() - tp0) / 1e6, 3)

            tb1 = _txr_time.monotonic_ns()
            rec["t_bundle_local"] = round((tb1 - tb0) / 1e6, 3)
            rec["bundle_end_mono_s"] = round(_txr_time.monotonic(), 6)
            return dict(
                host=self._host,
                host_index=self._host_index,
                tar=tar_name,
                summary=summary_name,
                ranks=list(self._host_ranks),
                tar_bytes=tar_bytes,
            )

        tb_ex0 = _txr_time.monotonic_ns()
        bundle_replies = _txr_sg.exchange(self.gather, w.rank, w.world_size, ("bundle", seg_number), bundle)
        rec["t_ex_bun"] = round((_txr_time.monotonic_ns() - tb_ex0) / 1e6, 3)
        bundles = sorted((b for b in bundle_replies if b is not None), key=lambda x: x["host_index"])

    protected = cmd_id is not None
    queue = self.history[protected]

    def publish():
        tp0 = _txr_time.monotonic_ns()
        if w.rank == 0:
            meta = dict(
                schema="tilexr_segment.v1",
                identity=w._clock_info["identity"],
                size=w.world_size,
                steps=seg_steps,
                sampling=dict(sampling_cfg) if sampling_cfg else None,
                protected=protected,
                cmd_id=cmd_id,
                layout="host_tar" if self.bundle_tar else "rank_dir",
                bundles=bundles,
                probe_bytes=sum(row[0] for row in evidence),
                clock_bytes=sum(row[1] for row in evidence),
                tar_bytes=sum(b["tar_bytes"] for b in bundles),
            )
            tmp = target / "segment.partial"
            tmp.write_text(_txr_json.dumps(meta, ensure_ascii=False), encoding="utf8")
            _txr_os.replace(tmp, target / "segment.json")
            if len(queue) == self.keep:
                (queue[0] / "segment.json").unlink(missing_ok=True)
        rec["t_pub_local"] = round((_txr_time.monotonic_ns() - tp0) / 1e6, 3)

    tpub0 = _txr_time.monotonic_ns()
    _txr_sg.exchange(self.gather, w.rank, w.world_size, ("publish", seg_number), publish)
    rec["t_pub"] = round((_txr_time.monotonic_ns() - tpub0) / 1e6, 3)

    if len(queue) == self.keep:
        old = queue.popleft()
        tfs0 = _txr_time.monotonic_ns()
        self._finish_summary(old)
        rec["t_finish_sum"] = round((_txr_time.monotonic_ns() - tfs0) / 1e6, 3)

        def remove():
            trm0 = _txr_time.monotonic_ns()
            if self.bundle_tar:
                if w.rank == self._host_leader:
                    for name in (
                        f"host_{self._host_index:05d}.tar",
                        f"host_{self._host_index:05d}.tar.partial",
                        f"host_{self._host_index:05d}.node_summary.json",
                        f"host_{self._host_index:05d}.node_summary.json.partial",
                    ):
                        (old / name).unlink(missing_ok=True)
            else:
                folder = old / f"rank{w.rank}"
                (folder / "hccl_probe.global.segment.bin").unlink(missing_ok=True)
                (folder / "clock.json").unlink(missing_ok=True)
                try:
                    folder.rmdir()
                except OSError:
                    pass
            rec["t_ex_exp_local"] = round((_txr_time.monotonic_ns() - trm0) / 1e6, 3)

        tex0 = _txr_time.monotonic_ns()
        _txr_sg.exchange(self.gather, w.rank, w.world_size, ("expire", seg_number), remove)
        if w.rank == 0:
            trd0 = _txr_time.monotonic_ns()
            try:
                old.rmdir()
            except OSError:
                pass
            rec["t_old_rmdir"] = round((_txr_time.monotonic_ns() - trd0) / 1e6, 3)
        rec["t_ex_exp"] = round((_txr_time.monotonic_ns() - tex0) / 1e6, 3)

    queue.append(target)
    ended = _txr_time.monotonic_ns()
    ended_s = _txr_time.monotonic()
    total_ms = (ended - started) / 1e6
    rec["t_total"] = round(total_ms, 3)
    rec["close_end_mono_s"] = round(ended_s, 6)
    with _TXR_REC_LOCK:
        _TXR_CLOSE_RECS.append(rec)

    w._clock_info["last_segment"] = dict(number=seg_number, pause_ms=total_ms)
    self.number += 1
    self.steps.clear()
    self._start_cal_index = None
    return seg_number


_txr_sg._write_node_summary = _txr_wrapped_write_sum
_txr_sg.Segments.__init__ = _txr_wrapped_init
_txr_sg.Segments.close = _txr_wrapped_close
_txr_sg.Segments.shutdown = _txr_wrapped_shutdown
'''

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
import time
from pathlib import Path

MONKEY_PATCH_SRC = __MONKEY_PATCH_JSON__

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
    "TXR_PROBE_LOG_DIR", "TXR_PROBE_DISABLE_POOL",
]

METRICS = [
    "t_mkdir", "t_rotate", "t_clock", "t_stat", "t_write_local", "t_ex_seg",
    "t_ex_bun", "t_pub_local", "t_pub", "t_finish_sum", "t_ex_exp_local",
    "t_ex_exp", "t_old_rmdir", "t_total",
]
LEADER_METRICS = [
    "t_tar_open", "t_tar_add", "t_tar_close", "t_tar_replace", "t_tar",
    "t_unlink_rmdir", "t_tar_stat", "t_submit", "t_bundle_local", "max_add_ms",
]


def _run(argv, timeout=60):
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


def _pick_free_port(start_port):
    for p in range(start_port, start_port + 120):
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
    rl = sorted(
        [d for d in rt.get("rank_list", []) if int(str(d["rank_id"])) in wanted],
        key=lambda x: int(str(x["rank_id"])),
    )
    new_rl = [dict(d, rank_id=str(ni)) for ni, d in enumerate(rl)]
    out_path.write_text(
        json.dumps({"version": rt.get("version", "2.0"), "status": rt.get("status", "completed"), "rank_list": new_rl}),
        encoding="utf-8",
    )


def _stat_rows(rows, key):
    pairs = sorted((float(r[key]), int(r["rank"])) for r in rows if r.get(key) is not None)
    if not pairs:
        return None
    vals = [p[0] for p in pairs]
    return [round(vals[0], 3), round(statistics.median(vals), 3), round(vals[-1], 3), pairs[-1][1]]


def _top5(rows, key):
    pairs = sorted(((float(r[key]), int(r["rank"])) for r in rows if r.get(key) is not None), reverse=True)
    return [[r, round(v, 3)] for v, r in pairs[:5]]


def _summarize_probe(tag, run_dir: Path, wall_s, all_ok, node_rcs, port, extra_env):
    timing_dir = run_dir / "timing"
    close_by_seg = {}
    shutdown_rows = []
    sum_rows = []
    if timing_dir.is_dir():
        for p in sorted(timing_dir.glob("rank*.jsonl")):
            for ln in p.read_text(encoding="utf-8", errors="replace").splitlines():
                ln = ln.strip()
                if not ln:
                    continue
                obj = json.loads(ln)
                if obj.get("kind") == "close":
                    close_by_seg.setdefault(int(obj["seg"]), []).append(obj)
                elif obj.get("kind") == "shutdown":
                    shutdown_rows.append(obj)
        for p in sorted(timing_dir.glob("summary_*.jsonl")):
            for ln in p.read_text(encoding="utf-8", errors="replace").splitlines():
                ln = ln.strip()
                if not ln:
                    continue
                sum_rows.append(json.loads(ln))

    # Parse iter times from node0.log
    n0 = run_dir / "logs/node0.log"
    iter_ms = []
    err_lines = []
    if n0.is_file():
        txt = n0.read_text(encoding="utf-8", errors="replace")
        for ln in txt.splitlines():
            m1 = ITER_RE.search(ln)
            m2 = re.search(r"elapsed time per iteration \(ms\)\s*:\s*([0-9.]+)", ln)
            if m1 and m2:
                iter_ms.append([int(m1.group(1)), round(float(m2.group(1)), 1)])
            if any(k in ln for k in ("Traceback", "RuntimeError:", "ValueError:", "rotate_failed")):
                err_lines.append(ln.strip()[:200])

    # Build sum lookup by (seg, host_index)
    sum_by_key = {(int(s["seg"]), int(s["host_index"])): s for s in sum_rows if s.get("seg") is not None}

    segs_out = []
    max_total_ms = 0.0
    max_running_total_ms = 0.0
    for seg in sorted(close_by_seg):
        rows = sorted(close_by_seg[seg], key=lambda r: int(r["rank"]))
        leaders = sorted([r for r in rows if r.get("is_leader")], key=lambda r: int(r["host_index"]))
        stats = {}
        for k in METRICS:
            st = _stat_rows(rows, k)
            if st is not None:
                # Omit all-zero optional metrics to keep compact
                if k in ("t_finish_sum", "t_ex_exp_local", "t_ex_exp", "t_old_rmdir") and st[2] == 0.0:
                    continue
                stats[k] = st
        tot_max = stats["t_total"][2] if "t_total" in stats else 0.0
        if tot_max > max_total_ms:
            max_total_ms = tot_max
        if len(rows[0]["steps"]) >= 5 and tot_max > max_running_total_ms:
            max_running_total_ms = tot_max

        l_out = []
        for lr in leaders:
            hi = int(lr["host_index"])
            item = {
                "h": hi,
                "r": int(lr["rank"]),
                "cs": lr["close_start_mono_s"],
                "ce": lr["close_end_mono_s"],
                "bs": lr["bundle_start_mono_s"],
                "be": lr["bundle_end_mono_s"],
                "tot": lr["t_total"],
                "rot": lr["t_rotate"],
                "clk": lr["t_clock"],
                "wl": lr["t_write_local"],
                "es": lr["t_ex_seg"],
                "eb": lr["t_ex_bun"],
                "pub": lr["t_pub"],
            }
            if lr.get("bundle_tar"):
                item.update({
                    "topen": lr["t_tar_open"],
                    "tadd": lr["t_tar_add"],
                    "tcls": lr["t_tar_close"],
                    "trep": lr["t_tar_replace"],
                    "tar": lr["t_tar"],
                    "tul": lr["t_unlink_rmdir"],
                    "tstat": lr["t_tar_stat"],
                    "tsub": lr["t_submit"],
                    "tbl": lr["t_bundle_local"],
                    "mar": lr["max_add_rank"],
                    "mam": lr["max_add_ms"],
                    "tb": lr["tar_bytes"],
                })
                if lr["t_tar_add"] >= 200.0 or lr["t_tar_replace"] >= 200.0 or lr["t_tar"] >= 500.0:
                    item["add_by_rank"] = lr["add_by_rank"]
            # Overlap with ANY summary on same host (especially seg-1!)
            ov = []
            for srec in sum_rows:
                if int(srec["host_index"]) == hi:
                    if srec["end_mono_s"] >= lr["close_start_mono_s"] and srec["start_mono_s"] <= lr["close_end_mono_s"]:
                        ov.append([int(srec["seg"]), srec["dur_ms"], srec["start_mono_s"], srec["end_mono_s"]])
            if ov:
                item["sum_ov"] = ov
            l_out.append(item)

        s_out = []
        for srec in sorted([s for s in sum_rows if int(s["seg"]) == seg], key=lambda x: int(x["host_index"])):
            s_out.append([int(srec["host_index"]), srec["start_mono_s"], srec["end_mono_s"], srec["dur_ms"]])

        segs_out.append({
            "seg": seg,
            "steps": rows[0]["steps"],
            "n": len(rows),
            "stats": stats,
            "top5_rot": _top5(rows, "t_rotate"),
            "top5_wl": _top5(rows, "t_write_local"),
            "top5_es": _top5(rows, "t_ex_seg"),
            "top5_eb": _top5(rows, "t_ex_bun") if rows[0].get("bundle_tar") else [],
            "leaders": l_out,
            "summaries": s_out,
        })

    # Shutdown stats (non-zero or leaders)
    sh_stat = _stat_rows(shutdown_rows, "t_shutdown_ms") if shutdown_rows else None
    sh_leaders = [[int(r["host_index"]), int(r["rank"]), r["t_shutdown_ms"]] for r in sorted(shutdown_rows, key=lambda x: int(x["rank"])) if r.get("is_leader")]

    return {
        "tag": tag,
        "all_ok": all_ok,
        "wall_s": wall_s,
        "node_rcs": node_rcs,
        "port": port,
        "env": extra_env,
        "max_total_ms": round(max_total_ms, 3),
        "max_running_total_ms": round(max_running_total_ms, 3),
        "n_close_recs": sum(len(v) for v in close_by_seg.values()),
        "n_sum_recs": len(sum_rows),
        "segs": segs_out,
        "shutdown_stat": sh_stat,
        "shutdown_leaders": sh_leaders,
        "iter_ms": iter_ms,
        "err_tail": err_lines[-5:],
    }


def _run_probe(cfg, tag, iters, extra_env, disable_pool, master_port, base_dir: Path, rt_path: Path, worker_ips, plib):
    psrc = cfg["pangu_source"]
    run_dir = base_dir / tag
    log_dir = run_dir / "logs"
    cap_dir = run_dir / "capture"
    timing_dir = run_dir / "timing"
    if run_dir.exists():
        shutil.rmtree(run_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    timing_dir.mkdir(parents=True, exist_ok=True)

    extra_args = list(cfg["pangu_args"]) + [
        "--train-iters", str(iters), "--seed", "42", "--log-interval", "1",
        "--enable-tilexr", "--tilexr-capture-dir", str(cap_dir), "--tilexr-probe-step-every", "1",
    ]
    ascend_keys = (
        "LD_LIBRARY_PATH", "ASCEND_HOME_PATH", "ASCEND_TOOLKIT_HOME",
        "ASCEND_OPP_PATH", "ASCEND_CUSTOM_OPP_PATH", "ATB_HOME_PATH",
        "ASCEND_AICPU_PATH", "TOOLCHAIN_HOME", "PATH",
    )
    ascend_exports = [f"export {k}={shlex.quote(os.environ[k])}" for k in ascend_keys if os.environ.get(k)]
    base_py = os.environ.get("PYTHONPATH", "")
    full_py = f"{psrc}:{base_py}" if base_py else psrc
    import threading
    abort_evt = threading.Event()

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
        MONKEY_PATCH_SRC,
        "sys.argv=['PanGu.entrypoints.pretrain_omni']+sys.argv[1:]",
        "runpy.run_module('PanGu.entrypoints.pretrain_omni',run_name='__main__')",
    ])

    def launch(it):
        nr, ip = it
        lf = log_dir / f"node{nr}.log"
        lt = cfg["local_tmp_root"]
        plog = f"{lt}/plog/{base_dir.name}_{tag}/n{nr}"
        pyc = f"{lt}/pycache/{base_dir.name}_{tag}/n{nr}"
        lpy = f"{lt}/launch_omni_{base_dir.name}_{tag}_n{nr}.py"
        env_map = dict(extra_env)
        env_map["TXR_PROBE_LOG_DIR"] = str(timing_dir)
        if disable_pool:
            env_map["TXR_PROBE_DISABLE_POOL"] = "1"
        lines = [
            "set -uo pipefail",
            f"mkdir -p {plog!r} {pyc!r} {str(log_dir)!r} {str(timing_dir)!r}",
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
            lpy_body,
            "EOF_TXR_L",
            f"export LD_PRELOAD={plib!r}",
            *[f"export {k}={shlex.quote(str(v))}" for k, v in sorted(env_map.items())],
            "env | grep -E '^(LD_PRELOAD|TILEXR_|TXR_PROBE_|IBV_|RDMAV_)' | sort > " + shlex.quote(str(log_dir / f"env{nr}.txt")) + " || true",
            f"torchrun --nnodes={len(worker_ips)} --nproc_per_node=8 --node_rank={nr} --master_addr={worker_ips[0]} --master_port={master_port} {shlex.quote(lpy)} " + " ".join(shlex.quote(str(x)) for x in extra_args) + f" >{shlex.quote(str(lf))} 2>&1",
            "exit $?",
        ]
        t0 = time.monotonic()
        av = ["bash", "-s"] if nr == 0 else _ssh_argv(ip, 2222, "bash -s")
        p = subprocess.Popen(av, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        p.stdin.write("\n".join(lines) + "\n")
        p.stdin.close()
        deadline = t0 + 300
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
                if nr != 0:
                    subprocess.run(_ssh_argv(ip, 2222, f"pkill -9 -f '[l]aunch_omni_{base_dir.name}_{tag}_n{nr}' || true"), capture_output=True, timeout=10)
                break
            time.sleep(0.5)
        if rc == 0:
            rc = p.returncode
        if rc != 0:
            abort_evt.set()
        return str(nr), rc

    t0 = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(worker_ips)) as ex:
        node_rcs = dict(ex.map(launch, list(enumerate(worker_ips))))
    wall_s = round(time.monotonic() - t0, 2)
    all_ok = all(v == 0 for v in node_rcs.values())
    time.sleep(0.5)
    return _summarize_probe(tag, run_dir, wall_s, all_ok, node_rcs, master_port, env_map_clean(extra_env, disable_pool))


def env_map_clean(extra_env, disable_pool):
    d = dict(extra_env)
    if disable_pool:
        d["TXR_PROBE_DISABLE_POOL"] = "1"
    return d


def main():
    rcfg = json.loads(sys.argv[1])
    ws = Path(rcfg["ws_root"])
    cfg_path = ws / "runs/pangu32p-big24l-r2/cfg.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg.setdefault("local_tmp_root", rcfg.get("local_tmp_root", "/tmp/tilexr-v028-pause"))
    base_dir = Path(rcfg["run_root"])
    base_dir.mkdir(parents=True, exist_ok=True)
    idxs = rcfg["worker_indices"]
    vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
    worker_ips = []
    for i in idxs:
        if i == 0:
            o = subprocess.run(["ip", "-4", "-o", "addr", "show", "eth0"], capture_output=True, text=True).stdout
        else:
            o = subprocess.run(_ssh_argv(vc[i], 2222, "ip -4 -o addr show eth0"), capture_output=True, text=True, timeout=15).stdout
        worker_ips.append(o.split()[3].split("/")[0])

    pre = _worker_idle(worker_ips, 2222)
    if not all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") for v in pre.values()):
        print("BPRC")
        print(json.dumps({"aborted": "not_idle", "pre": pre}))
        print("EPRC")
        return

    rt_sub = base_dir / "jobstart_hccl_sub.json"
    _slice_rt(idxs, rt_sub)
    _, plib, _ = _run(["tilexr-straggler", "probe-lib"], timeout=15)
    plib = plib.strip()

    # Probe A: host_tar default (steps=5, keep=8, 16 iters -> seg 0/1/2 running + seg 3 exit)
    env_a = {"TILEXR_SEGMENT_STEPS": "5", "TILEXR_SEGMENT_KEEP": "8", "PYTHONUNBUFFERED": "1"}
    pa = _run_probe(cfg, "A_host_tar", 16, env_a, False, _pick_free_port(30410), base_dir, rt_sub, worker_ips, plib)

    # Probe B: rank_dir control
    env_b = {"TILEXR_SEGMENT_BUNDLE_TAR": "0", "TILEXR_SEGMENT_STEPS": "5", "TILEXR_SEGMENT_KEEP": "8", "PYTHONUNBUFFERED": "1"}
    pb = _run_probe(cfg, "B_rank_dir", 16, env_b, False, _pick_free_port(30450), base_dir, rt_sub, worker_ips, plib)

    # Probe C: host_tar without background summary pool (only if A > 1000ms and B <= 1000ms)
    pc = None
    ran_c = False
    if pa["all_ok"] and pb["all_ok"] and pa["max_total_ms"] > 1000.0 and pb["max_total_ms"] <= 1000.0:
        ran_c = True
        pc = _run_probe(cfg, "C_host_tar_nopool", 16, env_a, True, _pick_free_port(30490), base_dir, rt_sub, worker_ips, plib)

    post = _worker_idle(worker_ips, 2222)
    out = {
        "cfg_path": str(cfg_path),
        "run_root": str(base_dir),
        "pre_ok": True,
        "probe_a": pa,
        "probe_b": pb,
        "ran_c": ran_c,
        "probe_c": pc,
        "post_idle": post,
    }
    (base_dir / "summary.json").write_text(json.dumps(out, indent=1), encoding="utf-8")

    wire = json.dumps(out)
    # Guard against 30KB Bridge RESULT limit by trimming add_by_rank/iter_ms if needed
    if len(wire) > 26000:
        for pk in ("probe_a", "probe_b", "probe_c"):
            p = out.get(pk)
            if not p:
                continue
            for sg in p.get("segs", []):
                sg.pop("top5_es", None)
                sg.pop("top5_eb", None)
                for lr in sg.get("leaders", []):
                    lr.pop("add_by_rank", None)
        wire = json.dumps(out)
    if len(wire) > 26000:
        for pk in ("probe_a", "probe_b", "probe_c"):
            p = out.get(pk)
            if not p:
                continue
            p["iter_ms"] = [x for x in p.get("iter_ms", []) if x[1] >= 600.0 or x[0] in (5, 10, 15, 16)]
        wire = json.dumps(out)
    if len(wire) > 26000:
        for pk in ("probe_a", "probe_b", "probe_c"):
            p = out.get(pk)
            if not p:
                continue
            for sg in p.get("segs", []):
                sg.pop("top5_wl", None)
        wire = json.dumps(out)

    print("BPRC")
    print(wire)
    print("EPRC")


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
        remote_src = REMOTE_DRIVER.replace("__MONKEY_PATCH_JSON__", json.dumps(MONKEY_PATCH_SRC))
        r = subprocess.run(
            c_ssh + [f"export PATH={py_dir}:$PATH; {py_bin} -B - {shlex.quote(json.dumps(args['remote_cfg']))}"],
            input=remote_src.encode("utf-8"), capture_output=True, timeout=900, creationflags=NO_WIN,
        )
        so = r.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BPRC\n" in so and "EPRC" in so:
            sys.stdout.write(so.split("BPRC\n", 1)[1].split("EPRC", 1)[0].strip() + "\n")
        else:
            sys.stdout.write(json.dumps({
                "aborted": "parse_fail",
                "rc": r.returncode,
                "err": _clean(r.stderr.decode("utf-8", "replace"), 300),
                "tail": _clean(so[-300:], 300),
            }) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 240)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
