#!/usr/bin/env python3
"""Split target.mkdir vs leaf folder.mkdir and test rank-0 precreate fix on real PanGu 32P."""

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

MONKEY_PATCH_SRC = r'''
import atexit as _txr_atexit
import json as _txr_json
import os as _txr_os
from pathlib import Path as _txr_Path
import time as _txr_time
import tilexr_straggler.segments as _txr_sg

_TXR_LOG_DIR = _txr_Path(_txr_os.environ["TXR_PROBE_LOG_DIR"])
_TXR_MODE = _txr_os.environ["TXR_MKDIR_MODE"]  # "split" or "r0_precreate" or "r0_precreate_all"
_TXR_RECS = []
_TXR_META = {"rank": None}
_txr_orig_init = _txr_sg.Segments.__init__
_txr_orig_shutdown = _txr_sg.Segments.shutdown


def _txr_flush():
    r = _TXR_META["rank"]
    if r is None or not _TXR_RECS:
        return
    _TXR_LOG_DIR.mkdir(parents=True, exist_ok=True)
    with (_TXR_LOG_DIR / f"rank{r}.jsonl").open("a", encoding="utf-8") as fh:
        for rec in _TXR_RECS:
            fh.write(_txr_json.dumps(rec) + "\n")
    _TXR_RECS.clear()


_txr_atexit.register(_txr_flush)


def _txr_init(self, window, gather, topology, length, keep, rotate, *, bundle_tar=True):
    _txr_orig_init(self, window, gather, topology, length, keep, rotate, bundle_tar=bundle_tar)
    _TXR_META["rank"] = window.rank


def _txr_shutdown(self):
    try:
        return _txr_orig_shutdown(self)
    finally:
        _txr_flush()


def _txr_close(self, *, cmd_id=None):
    if not self.steps:
        return None
    started = _txr_time.monotonic_ns()
    w = self.window
    seg_number = self.number
    seg_steps = list(self.steps)
    target = self.root / f"{seg_number:08d}"
    seg_clock = self._segment_clock_info()
    sampling_cfg = seg_clock.get("sampling")
    phase = ("segment", seg_number, tuple(seg_steps), cmd_id)

    rec = {
        "rank": w.rank,
        "host_index": self._host_index,
        "seg": seg_number,
        "steps": seg_steps,
        "mode": _TXR_MODE,
        "t_pre": 0.0,
        "t_pre_local": 0.0,
        "t_stat_root": 0.0,
        "t_mkdir_target": 0.0,
        "target_res": "",
        "t_mkdir_leaf": 0.0,
        "t_rotate": 0.0,
        "t_clock": 0.0,
        "t_write_local": 0.0,
        "t_ex_seg": 0.0,
        "t_pub": 0.0,
        "t_total": 0.0,
    }

    if _TXR_MODE in ("r0_precreate", "r0_precreate_all"):
        def precreate():
            tp0 = _txr_time.monotonic_ns()
            if w.rank == 0:
                target.mkdir(parents=True, exist_ok=True)
                if _TXR_MODE == "r0_precreate_all":
                    for rr in range(w.world_size):
                        (target / f"rank{rr}").mkdir(exist_ok=True)
            rec["t_pre_local"] = round((_txr_time.monotonic_ns() - tp0) / 1e6, 3)

        tpe0 = _txr_time.monotonic_ns()
        _txr_sg.exchange(self.gather, w.rank, w.world_size, ("pre", seg_number), precreate)
        rec["t_pre"] = round((_txr_time.monotonic_ns() - tpe0) / 1e6, 3)

    def write():
        tw0 = _txr_time.monotonic_ns()
        folder = target / f"rank{w.rank}"

        if _TXR_MODE == "split":
            a = _txr_time.monotonic_ns()
            try:
                _txr_os.stat(self.root)
            except OSError:
                pass
            rec["t_stat_root"] = round((_txr_time.monotonic_ns() - a) / 1e6, 3)

            a = _txr_time.monotonic_ns()
            try:
                _txr_os.mkdir(target)
                rec["target_res"] = "ok"
            except FileExistsError:
                rec["target_res"] = "eexist"
            except OSError as exc:
                rec["target_res"] = f"err:{exc.errno}"
                target.mkdir(parents=True, exist_ok=True)
            rec["t_mkdir_target"] = round((_txr_time.monotonic_ns() - a) / 1e6, 3)

            a = _txr_time.monotonic_ns()
            folder.mkdir(exist_ok=True)
            rec["t_mkdir_leaf"] = round((_txr_time.monotonic_ns() - a) / 1e6, 3)
        elif _TXR_MODE == "r0_precreate":
            a = _txr_time.monotonic_ns()
            folder.mkdir(exist_ok=True)
            rec["t_mkdir_leaf"] = round((_txr_time.monotonic_ns() - a) / 1e6, 3)
        else:
            # r0_precreate_all: no mkdir at all in write()
            pass

        path = folder / "hccl_probe.global.segment.bin"
        a = _txr_time.monotonic_ns()
        if self.rotate(w._global, _txr_os.fsencode(path)):
            raise RuntimeError("rotate_failed")
        rec["t_rotate"] = round((_txr_time.monotonic_ns() - a) / 1e6, 3)
        a = _txr_time.monotonic_ns()
        self._write_segment_clock(folder, seg_clock)
        rec["t_clock"] = round((_txr_time.monotonic_ns() - a) / 1e6, 3)
        st = (path.stat().st_size, (folder / "clock.json").stat().st_size)
        rec["t_write_local"] = round((_txr_time.monotonic_ns() - tw0) / 1e6, 3)
        return st

    te0 = _txr_time.monotonic_ns()
    evidence = _txr_sg.exchange(self.gather, w.rank, w.world_size, phase, write)
    rec["t_ex_seg"] = round((_txr_time.monotonic_ns() - te0) / 1e6, 3)

    bundles = []
    protected = cmd_id is not None
    queue = self.history[protected]

    def publish():
        if w.rank == 0:
            meta = dict(
                schema="tilexr_segment.v1",
                identity=w._clock_info["identity"],
                size=w.world_size,
                steps=seg_steps,
                sampling=dict(sampling_cfg) if sampling_cfg else None,
                protected=protected,
                cmd_id=cmd_id,
                layout="rank_dir",
                bundles=bundles,
                probe_bytes=sum(row[0] for row in evidence),
                clock_bytes=sum(row[1] for row in evidence),
                tar_bytes=0,
            )
            tmp = target / "segment.partial"
            tmp.write_text(_txr_json.dumps(meta, ensure_ascii=False), encoding="utf8")
            _txr_os.replace(tmp, target / "segment.json")

    tpub0 = _txr_time.monotonic_ns()
    _txr_sg.exchange(self.gather, w.rank, w.world_size, ("publish", seg_number), publish)
    rec["t_pub"] = round((_txr_time.monotonic_ns() - tpub0) / 1e6, 3)

    queue.append(target)
    total_ms = (_txr_time.monotonic_ns() - started) / 1e6
    rec["t_total"] = round(total_ms, 3)
    _TXR_RECS.append(rec)
    w._clock_info["last_segment"] = dict(number=seg_number, pause_ms=total_ms)
    self.number += 1
    self.steps.clear()
    self._start_cal_index = None
    return seg_number


_txr_sg.Segments.__init__ = _txr_init
_txr_sg.Segments.close = _txr_close
_txr_sg.Segments.shutdown = _txr_shutdown
'''

REMOTE = r'''#!/usr/bin/env python3
import concurrent.futures, json, os, shlex, shutil, signal, socket, statistics, subprocess, sys, threading, time
from pathlib import Path

MONKEY_PATCH_SRC = __MONKEY_PATCH_JSON__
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
    "TXR_PROBE_LOG_DIR", "TXR_MKDIR_MODE",
]

def _ssh(ip, cmd):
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
        av = ["python3", "-B", "-"] if idx == 0 else _ssh(ip, "python3 -B -")
        r = subprocess.run(av, input=code, capture_output=True, text=True, timeout=25)
        so = (r.stdout or "").replace("\r", "")
        if "BC\n" in so and "EC" in so:
            return str(idx), {"ok": True, **json.loads(so.split("BC\n", 1)[1].split("EC", 1)[0].strip())}
        return str(idx), {"ok": False, "rc": r.returncode}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(worker_ips)) as ex:
        return dict(ex.map(one, list(enumerate(worker_ips))))

def _pick_free_port(start_port):
    for p in range(start_port, start_port + 80):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try: s.bind(("", p)); return p
            except OSError: continue
    raise RuntimeError("no free port")

def _stat(rows, key):
    pairs = sorted((float(r[key]), int(r["rank"])) for r in rows)
    vals = [p[0] for p in pairs]
    return [round(vals[0], 3), round(statistics.median(vals), 3), round(vals[-1], 3), pairs[-1][1]]

def _run_case(cfg, tag, mode, iters, port, base_dir: Path, rt_path: Path, worker_ips, plib):
    psrc = cfg["pangu_source"]
    run_dir = base_dir / tag
    log_dir = run_dir / "logs"
    cap_dir = run_dir / "capture"
    timing_dir = run_dir / "timing"
    if run_dir.exists(): shutil.rmtree(run_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    timing_dir.mkdir(parents=True, exist_ok=True)
    extra_args = list(cfg["pangu_args"]) + [
        "--train-iters", str(iters), "--seed", "42", "--log-interval", "1",
        "--enable-tilexr", "--tilexr-capture-dir", str(cap_dir), "--tilexr-probe-step-every", "1",
    ]
    ascend_keys = ("LD_LIBRARY_PATH","ASCEND_HOME_PATH","ASCEND_TOOLKIT_HOME","ASCEND_OPP_PATH","ASCEND_CUSTOM_OPP_PATH","ATB_HOME_PATH","ASCEND_AICPU_PATH","TOOLCHAIN_HOME","PATH")
    ascend_exports = [f"export {k}={shlex.quote(os.environ[k])}" for k in ascend_keys if os.environ.get(k)]
    base_py = os.environ.get("PYTHONPATH", "")
    full_py = f"{psrc}:{base_py}" if base_py else psrc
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
            "export TILEXR_SEGMENT_BUNDLE_TAR=0",
            "export TILEXR_SEGMENT_STEPS=5",
            "export TILEXR_SEGMENT_KEEP=8",
            "export PYTHONUNBUFFERED=1",
            f"export TXR_PROBE_LOG_DIR={shlex.quote(str(timing_dir))}",
            f"export TXR_MKDIR_MODE={shlex.quote(mode)}",
            f"torchrun --nnodes={len(worker_ips)} --nproc_per_node=8 --node_rank={nr} --master_addr={worker_ips[0]} --master_port={port} {shlex.quote(lpy)} " + " ".join(shlex.quote(str(x)) for x in extra_args) + f" >{shlex.quote(str(lf))} 2>&1",
            "exit $?",
        ]
        t0 = time.monotonic()
        av = ["bash", "-s"] if nr == 0 else _ssh(ip, "bash -s")
        p = subprocess.Popen(av, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        p.stdin.write("\n".join(lines) + "\n"); p.stdin.close()
        deadline = t0 + 300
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

    t0 = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        node_rcs = dict(ex.map(launch, list(enumerate(worker_ips))))
    wall_s = round(time.monotonic() - t0, 2)
    time.sleep(0.5)
    by_seg = {}
    for p in sorted(timing_dir.glob("rank*.jsonl")):
        for ln in p.read_text(encoding="utf-8", errors="replace").splitlines():
            if ln.strip():
                o = json.loads(ln)
                by_seg.setdefault(int(o["seg"]), []).append(o)
    segs_out = []
    for s in sorted(by_seg):
        rows = by_seg[s]
        by_h = {}
        res_cnt = {}
        for r in rows:
            by_h.setdefault(str(r["host_index"]), []).append(r)
            if r.get("target_res"):
                res_cnt[r["target_res"]] = res_cnt.get(r["target_res"], 0) + 1
        h_summary = {
            h: {
                "sr": [round(min(x["t_stat_root"] for x in hrs), 1), round(max(x["t_stat_root"] for x in hrs), 1)],
                "mt": [round(min(x["t_mkdir_target"] for x in hrs), 1), round(max(x["t_mkdir_target"] for x in hrs), 1)],
                "ml": [round(min(x["t_mkdir_leaf"] for x in hrs), 1), round(max(x["t_mkdir_leaf"] for x in hrs), 1)],
                "ok": sum(1 for x in hrs if x["target_res"] == "ok"),
                "pre": [round(min(x["t_pre"] for x in hrs), 1), round(max(x["t_pre"] for x in hrs), 1)],
                "tot": round(max(x["t_total"] for x in hrs), 1),
            } for h, hrs in sorted(by_h.items())
        }
        segs_out.append({
            "seg": s,
            "steps": rows[0]["steps"],
            "n": len(rows),
            "target_res": res_cnt,
            "t_pre": _stat(rows, "t_pre"),
            "t_pre_local": _stat(rows, "t_pre_local"),
            "t_stat_root": _stat(rows, "t_stat_root"),
            "t_mkdir_target": _stat(rows, "t_mkdir_target"),
            "t_mkdir_leaf": _stat(rows, "t_mkdir_leaf"),
            "t_rotate": _stat(rows, "t_rotate"),
            "t_clock": _stat(rows, "t_clock"),
            "t_ex_seg": _stat(rows, "t_ex_seg"),
            "t_pub": _stat(rows, "t_pub"),
            "t_total": _stat(rows, "t_total"),
            "by_host": h_summary,
        })
    return {"tag": tag, "mode": mode, "all_ok": all(v == 0 for v in node_rcs.values()), "wall_s": wall_s, "node_rcs": node_rcs, "segs": segs_out}

def main():
    rcfg = json.loads(sys.argv[1])
    ws = Path(rcfg["ws_root"])
    cfg = json.loads((ws / "runs/pangu32p-big24l-r2/cfg.json").read_text(encoding="utf-8"))
    cfg.setdefault("local_tmp_root", rcfg["local_tmp_root"])
    base_dir = Path(rcfg["run_root"])
    base_dir.mkdir(parents=True, exist_ok=True)
    idxs = rcfg["worker_indices"]
    vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
    worker_ips = []
    for i in idxs:
        o = subprocess.run(["ip", "-4", "-o", "addr", "show", "eth0"], capture_output=True, text=True).stdout if i == 0 else subprocess.run(_ssh(vc[i], "ip -4 -o addr show eth0"), capture_output=True, text=True, timeout=15).stdout
        worker_ips.append(o.split()[3].split("/")[0])
    pre = _worker_idle(worker_ips)
    if not all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") for v in pre.values()):
        print("BSF"); print(json.dumps({"aborted": "not_idle", "pre": pre})); print("ESF"); return

    rt_sub = base_dir / "jobstart_hccl_sub.json"
    rt = json.loads(Path("/user/config/jobstart_hccl.json").read_bytes())
    wanted = {i * 8 + lr for i in idxs for lr in range(8)}
    rl = sorted([d for d in rt.get("rank_list", []) if int(str(d["rank_id"])) in wanted], key=lambda x: int(str(x["rank_id"])))
    rt_sub.write_text(json.dumps({"version": rt.get("version", "2.0"), "status": rt.get("status", "completed"), "rank_list": [dict(d, rank_id=str(ni)) for ni, d in enumerate(rl)]}), encoding="utf-8")
    plib = subprocess.run(["tilexr-straggler", "probe-lib"], capture_output=True, text=True, timeout=15).stdout.strip()

    pd = _run_case(cfg, "D_split", "split", 11, _pick_free_port(30610), base_dir, rt_sub, worker_ips, plib)
    pe = _run_case(cfg, "E_r0_precreate", "r0_precreate", 11, _pick_free_port(30640), base_dir, rt_sub, worker_ips, plib)
    pf = None
    # If r0_precreate still stalls > 1s on running seg 1, also test r0_precreate_all!
    s1_e = [x for x in pe["segs"] if x["seg"] == 1]
    if s1_e and s1_e[0]["t_total"][2] > 1000.0:
        pf = _run_case(cfg, "F_r0_precreate_all", "r0_precreate_all", 11, _pick_free_port(30670), base_dir, rt_sub, worker_ips, plib)

    post = _worker_idle(worker_ips)
    out = {"D_split": pd, "E_r0_precreate": pe, "F_r0_precreate_all": pf, "post_idle": post}
    (base_dir / "split_fix_summary.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("BSF")
    print(json.dumps(out))
    print("ESF")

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
        remote_src = REMOTE.replace("__MONKEY_PATCH_JSON__", json.dumps(MONKEY_PATCH_SRC))
        r = subprocess.run(
            [ssh_bin, *opts, f"root@{args['entry_host']}", f"export PATH={py_dir}:$PATH; {py_bin} -B - {shlex.quote(json.dumps(args['remote_cfg']))}"],
            input=remote_src.encode("utf-8"), capture_output=True, timeout=900, creationflags=NO_WIN,
        )
        so = r.stdout.decode("utf-8", "replace").replace("\r", "")
        if "BSF\n" in so and "ESF" in so:
            sys.stdout.write(so.split("BSF\n", 1)[1].split("ESF", 1)[0].strip() + "\n")
        else:
            sys.stdout.write(json.dumps({"rc": r.returncode, "err": CTRL_RE.sub("?", r.stderr.decode("utf-8", "replace")[-300:])}) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"err": str(exc)[:200]}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
