#!/usr/bin/env python3
"""Experiment 1: v0.2.11+ 3-state true slow-link closed loop (healthy -> 30-50% w0<->w1 HCCL hog -> recovery).

Zero TileXR/PanGu edits; strictly touches worker-0..3 only (hog on w0<->w1 only);
pre-warmed IDLE->RUN->STOP loopback control with hard timeout, HCCL_BUFFSIZE=64, and try/finally killpg cleanup.
"""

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

REMOTE_EXP1 = r'''#!/usr/bin/env python3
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
import subprocess
import sys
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
    "TILEXR_LINK_ENDPOINT",
]

HOG_PY = r"""
import json, socket, sys, time
import torch
import torch.distributed as dist
import torch_npu

role = int(sys.argv[1])
local_rank = int(sys.argv[2])
master_ip = sys.argv[3]
master_port = int(sys.argv[4])
buf_mb = int(sys.argv[5])
sleep_ms = float(sys.argv[6])
dur_s = float(sys.argv[7])
ctl_port = int(sys.argv[8])
ctl_host = sys.argv[9]

torch.npu.set_device(local_rank)
world_size = 16
rank = role * 8 + local_rank
peer = (1 - role) * 8 + local_rank
dist.init_process_group(
    backend="hccl",
    init_method=f"tcp://{master_ip}:{master_port}",
    rank=rank,
    world_size=world_size,
)
# Separate pure-CPU gloo group so IDLE polling makes ZERO NPU/HCCL calls!
ctl_pg = dist.new_group(backend="gloo")
n_elems = (buf_mb * 1024 * 1024) // 2
tx = torch.ones(n_elems, dtype=torch.float16, device=f"npu:{local_rank}")
rx = torch.empty_like(tx)
# Warmup 2 rounds to complete lazy HCCL comm build BEFORE entering silent gloo-only IDLE state!
for _ in range(2):
    ops = [dist.P2POp(dist.isend, tx, peer), dist.P2POp(dist.irecv, rx, peer)]
    for w in dist.batch_isend_irecv(ops):
        w.wait()
torch.npu.synchronize()
free_b, total_b = torch.npu.mem_get_info()
used_mib = round((total_b - free_b) / (1024 * 1024), 1)
alloc_mib = round(torch.npu.memory_allocated() / (1024 * 1024), 1)
if rank == 0:
    print("HOGREADY=" + json.dumps({"used_mib": used_mib, "alloc_mib": alloc_mib}), flush=True)

def poll_mode(cur_mode, force_stop=False):
    if rank == 0:
        if force_stop:
            cur_mode = "STOP"
        else:
            try:
                with socket.create_connection((ctl_host, ctl_port), timeout=0.5) as s:
                    s.sendall(b"GET\n")
                    data = s.recv(16).decode("ascii", "ignore").strip()
                    if data in ("IDLE", "RUN", "STOP"):
                        cur_mode = data
            except Exception:
                pass
    obj = [cur_mode]
    dist.broadcast_object_list(obj, src=0, group=ctl_pg)
    return obj[0]

deadline = time.monotonic() + max(dur_s, 140.0)
run_deadline = None
mode = "IDLE"
run_iters = 0
run_s = 0.0
last_log = 0.0
poll_every = max(1, 20 if buf_mb <= 64 else 8)
while True:
    now = time.monotonic()
    if mode != "RUN" or (run_iters % poll_every == 0):
        force_stop = (now >= deadline) or (run_deadline is not None and now >= run_deadline)
        new_mode = poll_mode(mode, force_stop=force_stop)
        if new_mode == "RUN" and mode != "RUN":
            run_deadline = now + 80.0
            last_log = now
            if rank == 0:
                print(f"HOGACTIVE={time.monotonic():.3f}", flush=True)
        mode = new_mode
    if mode == "STOP":
        break
    if mode == "IDLE":
        time.sleep(0.02)
        continue
    ts = time.monotonic()
    ops = [dist.P2POp(dist.isend, tx, peer), dist.P2POp(dist.irecv, rx, peer)]
    for w in dist.batch_isend_irecv(ops):
        w.wait()
    torch.npu.synchronize()
    if sleep_ms > 0:
        time.sleep(sleep_ms / 1000.0)
    run_iters += 1
    run_s += time.monotonic() - ts
    if rank == 0 and (run_iters == 1 or time.monotonic() - last_log >= 0.5):
        g_cur = round((run_iters * buf_mb * 1024 * 1024 / 1e9) / run_s, 2) if run_s > 0 else 0.0
        print(f"HOGRUN={run_iters},{round(run_s,3)},{g_cur}", flush=True)
        last_log = time.monotonic()

if rank == 0:
    g = round((run_iters * buf_mb * 1024 * 1024 / 1e9) / run_s, 2) if run_s > 0 else 0.0
    print("HOGDONE=" + json.dumps({"ts_done": round(time.monotonic(), 3), "run_iters": run_iters, "run_s": round(run_s, 3), "per_card_gbps_oneway": g, "per_host_gbps_oneway": round(8 * g, 2), "used_mib": used_mib, "alloc_mib": alloc_mib}), flush=True)
dist.destroy_process_group()
"""

EXP1_WRAPPER = r"""
import json as _txr_json, os as _txr_os, socket as _txr_sock, time as _txr_time
from pathlib import Path as _txr_Path
import tilexr_straggler as _txr_pkg
import tilexr_straggler.training as _txr_tr
import tilexr_straggler.segments as _txr_sg

_TXR_CTL_HOST = _txr_os.environ["TXR_HOG_CTL_HOST"]
_TXR_CTL_PORT = int(_txr_os.environ["TXR_HOG_CTL_PORT"])
_TXR_META_DIR = _txr_Path(_txr_os.environ["TXR_E1_META_DIR"])
_TXR_EVTS = []

def _txr_send_ctl(cmd):
    try:
        with _txr_sock.create_connection((_TXR_CTL_HOST, _TXR_CTL_PORT), timeout=1.0) as s:
            s.sendall((cmd + "\n").encode("ascii"))
    except Exception as exc:
        _TXR_EVTS.append({"err": repr(exc)[:100], "cmd": cmd})

_orig_ts = _txr_tr.training_session
def _wrap_ts(*args, **kwargs):
    kwargs["segment_steps"] = 5
    kwargs["segment_keep"] = 6
    kwargs.pop("link_check_profile", None)
    return _orig_ts(*args, **kwargs)
_txr_tr.training_session = _wrap_ts
_txr_pkg.training_session = _wrap_ts

_orig_close = _txr_sg.Segments.close
def _wrap_close(self, *args, **kwargs):
    seg_no = self.number
    rv = _orig_close(self, *args, **kwargs)
    if self.window.rank == 0:
        if seg_no == 0:
            _txr_send_ctl("SET:RUN")
            _TXR_EVTS.append({"seg": 0, "action": "RUN", "ts": round(_txr_time.monotonic(), 3)})
            _txr_time.sleep(0.8)
        elif seg_no == 1:
            _txr_send_ctl("SET:STOP")
            _TXR_EVTS.append({"seg": 1, "action": "STOP", "ts": round(_txr_time.monotonic(), 3)})
            _txr_time.sleep(1.5)
    return rv
_txr_sg.Segments.close = _wrap_close

_orig_shutdown = _txr_sg.Segments.shutdown
def _wrap_shutdown(self, *args, **kwargs):
    rv = _orig_shutdown(self, *args, **kwargs)
    if self.window.rank == 0:
        _TXR_META_DIR.mkdir(parents=True, exist_ok=True)
        (_TXR_META_DIR / "exp1_r0.json").write_text(_txr_json.dumps({"events": _TXR_EVTS, "dyn_events": list(self.window._clock_info.get("dynamic_events") or [])}), encoding="utf-8")
    return rv
_txr_sg.Segments.shutdown = _wrap_shutdown
"""


def _ssh(ip, cmd):
    return [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR",
        f"root@{ip}", cmd,
    ]


def _local_ip():
    return subprocess.run(["ip", "-4", "-o", "addr", "show", "eth0"], capture_output=True, text=True).stdout.split()[3].split("/")[0]


def _idle_and_tmp(ips):
    my_ip = _local_ip()
    code = (
        "import json, os, subprocess\nfrom pathlib import Path\n"
        "smi=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10).stdout\n"
        "idle=sum(1 for l in smi.splitlines() if 'No running processes found in NPU' in l)\n"
        "me=os.getpid(); left=[]\n"
        "for pid in os.listdir('/proc'):\n"
        "  if not pid.isdigit() or int(pid)==me: continue\n"
        "  try: c=open(f'/proc/{pid}/cmdline','rb').read().replace(b'\\x00',b' ').decode('utf-8','replace')\n"
        "  except OSError: continue\n"
        "  if any(k in c for k in ('pretrain_omni','torchrun','txr_hog_')): left.append(int(pid))\n"
        "tl=sum(1 for r in Path('/tmp').glob('tilexr-link-*') for p in r.rglob('*') if p.is_file())\n"
        "print('BI'); print(json.dumps({'host':os.uname().nodename.split('.')[0],'idle':idle,'leftover':left,'tmp_link':tl})); print('EI')\n"
    )
    def one(it):
        idx, ip = it
        av = ["python3", "-B", "-"] if ip == my_ip else _ssh(ip, "python3 -B -")
        r = subprocess.run(av, input=code, capture_output=True, text=True, timeout=25)
        so = (r.stdout or "").replace("\r", "")
        if "BI\n" in so and "\nEI" in so:
            return str(idx), {"ok": True, **json.loads(so.split("BI\n", 1)[1].split("\nEI", 1)[0].strip())}
        return str(idx), {"ok": False, "rc": r.returncode}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(ips)) as ex:
        return dict(ex.map(one, list(enumerate(ips))))


def _free_port(start):
    for p in range(start, start + 80):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("", p))
                return p
            except OSError:
                continue
    raise RuntimeError("no free port")


def _install_verify(ips, py_bin, whl_path: str):
    my_ip = _local_ip()
    code = (
        "import hashlib, json, subprocess, sys\n"
        f"r=subprocess.run([{py_bin!r},'-m','pip','install','--no-deps','--force-reinstall',{whl_path!r}],capture_output=True,text=True,timeout=120)\n"
        "if r.returncode!=0: print('BI'); print(json.dumps({'ok':False,'err':(r.stderr or '')[-180:]})); print('EI'); sys.exit(0)\n"
        f"c=subprocess.run([{py_bin!r},'-B','-c','import hashlib,json,importlib.metadata as md,tilexr_straggler; from tilexr_straggler._libs import probe_lib_path; from pathlib import Path; ld=Path(tilexr_straggler.__file__).parent/\"lib\"; ll=ld/\"libtilexr-link.so\"; print(json.dumps({{\"ver\":md.version(\"tilexr-straggler\"),\"ll_size\":ll.stat().st_size,\"ll_sha12\":hashlib.sha256(ll.read_bytes()).hexdigest()[:12],\"plib\":str(probe_lib_path())}}))'],capture_output=True,text=True,timeout=20)\n"
        "d=json.loads(c.stdout.strip().splitlines()[-1]) if c.returncode==0 else {'err':c.stderr[-140:]}\n"
        "print('BI'); print(json.dumps({'ok':(c.returncode==0),**d})); print('EI')\n"
    )
    def one(it):
        idx, ip = it
        av = [py_bin, "-B", "-"] if ip == my_ip else _ssh(ip, f"{py_bin} -B -")
        r = subprocess.run(av, input=code, capture_output=True, text=True, timeout=150)
        so = (r.stdout or "").replace("\r", "")
        if "BI\n" in so and "\nEI" in so:
            return str(idx), json.loads(so.split("BI\n", 1)[1].split("\nEI", 1)[0].strip())
        return str(idx), {"ok": False, "rc": r.returncode}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(ips)) as ex:
        return dict(ex.map(one, list(enumerate(ips))))


def _slice_rt(idxs, out_path: Path):
    rt = json.loads(Path("/user/config/jobstart_hccl.json").read_bytes())
    wanted = {i * 8 + lr for i in idxs for lr in range(8)}
    rl = sorted([d for d in rt.get("rank_list", []) if int(str(d["rank_id"])) in wanted], key=lambda x: int(str(x["rank_id"])))
    out_path.write_text(json.dumps({"version": rt.get("version", "2.0"), "status": rt.get("status", "completed"), "rank_list": [dict(d, rank_id=str(ni)) for ni, d in enumerate(rl)]}), encoding="utf-8")


def _parse_times_losses(log_dir: Path):
    for name in ("node3.log", "node2.log", "node1.log", "node0.log"):
        lp = log_dir / name
        if not lp.is_file():
            continue
        it_ms = {}
        for ln in lp.read_text(encoding="utf-8", errors="replace").splitlines():
            mi = ITER_RE.search(ln)
            if not mi:
                continue
            mt = re.search(r"elapsed time per iteration \(ms\)\s*:\s*([0-9.eE+-]+)", ln)
            if mt:
                it_ms[int(mi.group(1))] = float(mt.group(1))
        if it_ms:
            return it_ms
    return {}


def _analyze_segs_on(host_ip: str, my_ip: str, cap_dir: Path, py_bin: str):
    code = (
        "import json, shlex, subprocess, sys\nfrom pathlib import Path\n"
        "from tilexr_straggler.link_analysis import _layer_edges_and_skew, _server_matrix\n"
        "from tilexr_straggler.link_topology import LAYER_32P\n"
        "cap_dir, py_bin = Path(sys.argv[1]), sys.argv[2]\n"
        "py_dir = str(Path(py_bin).parent)\n"
        "sroot = cap_dir / 'segments'\n"
        "ident = next((p for p in sorted(sroot.iterdir()) if p.is_dir()), None) if sroot.is_dir() else None\n"
        "out = []\n"
        "if ident is not None:\n"
        "  for sd in sorted(p for p in ident.iterdir() if p.is_dir() and (p / 'segment.json').is_file()):\n"
        "    sj = json.loads((sd / 'segment.json').read_text(encoding='utf-8'))\n"
        "    lsums = sorted(sd.glob('host_*.link_summary.json'))\n"
        "    al = smat_us = None\n"
        "    if lsums:\n"
        "      r = subprocess.run(['bash','-c',f'export PATH={shlex.quote(py_dir)}:$PATH; tilexr-straggler analyze-link {shlex.quote(str(sd))}'],capture_output=True,text=True,timeout=60)\n"
        "      so = (r.stdout or '').replace('\\r',''); idx = so.find('{')\n"
        "      if r.returncode == 0 and idx >= 0:\n"
        "        pj = json.loads(so[idx:]); d0 = (pj.get('domains') or [{}])[0]; an = d0.get('analysis') or {}\n"
        "        al = {'status':pj.get('status'),'healthy':pj.get('healthy'),'fault_class':an.get('fault_class'),'suspects':an.get('suspects'),'direction':an.get('direction'),'evidence':an.get('evidence')}\n"
        "      reps, srvs = [], None\n"
        "      for f in lsums:\n"
        "        d = json.loads(f.read_text(encoding='utf-8'))\n"
        "        if srvs is None: srvs = d.get('server_of_domain_rank')\n"
        "        reps.extend(d.get('ranks') or [])\n"
        "      if srvs:\n"
        "        meta, ebl, _ = _layer_edges_and_skew(reps)\n"
        "        lid32 = next((l for l, m in meta.items() if m['layer_kind'] == LAYER_32P), None)\n"
        "        if lid32 is not None:\n"
        "          sm = _server_matrix(ebl[lid32], srvs)\n"
        "          smat_us = {f'{s[:8]}->{d[:8]}': round(v / 1e3, 1) for (s, d), v in sorted(sm.items())}\n"
        "    ra = subprocess.run(['bash','-c',f'export PATH={shlex.quote(py_dir)}:$PATH; tilexr-straggler analyze-hccl --minimum-ns 1000000 --marker-noise-ns 10000 {shlex.quote(str(sd))}'],capture_output=True,text=True,timeout=180)\n"
        "    ao = (ra.stdout or '').replace('\\r',''); aidx = ao.find('{'); hs = {}\n"
        "    if ra.returncode == 0 and aidx >= 0:\n"
        "      hj = json.loads(ao[aidx:]); hs = {'status': hj.get('status')}\n"
        "      if isinstance(hj.get('families'), list) and hj['families']: hs['top_family'] = hj['families'][0]\n"
        "      if isinstance(hj.get('summary'), dict): hs['summary'] = hj['summary']\n"
        "    out.append({'seg': sd.name, 'steps': sj.get('steps'), 'n_lsums': len(lsums), 'analyze_link': al, 'smat_32p_us': smat_us, 'analyze_hccl': hs})\n"
        "print('BA'); print(json.dumps(out)); print('EA')\n"
    )
    av = [py_bin, "-B", "-", str(cap_dir), py_bin] if host_ip == my_ip else _ssh(host_ip, f"{shlex.quote(py_bin)} -B - {shlex.quote(str(cap_dir))} {shlex.quote(py_bin)}")
    r = subprocess.run(av, input=code, capture_output=True, text=True, timeout=300)
    so = (r.stdout or "").replace("\r", "")
    if "BA\n" in so and "\nEA" in so:
        return json.loads(so.split("BA\n", 1)[1].split("\nEA", 1)[0].strip())
    return [{"err": "analyze_failed", "rc": r.returncode}]


class CtlServer:
    def __init__(self, port, bind_host="localhost"):
        self.state = "IDLE"
        self.lock = threading.Lock()
        self.stop_evt = threading.Event()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind((bind_host, port))
        self.sock.listen(16)
        self.sock.settimeout(0.5)
        self.thr = threading.Thread(target=self._serve, daemon=True)
        self.thr.start()

    def _serve(self):
        while not self.stop_evt.is_set():
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                conn.settimeout(0.2)
                msg = b""
                try:
                    msg = conn.recv(32)
                except socket.timeout:
                    pass
                txt = msg.decode("ascii", "ignore").strip()
                with self.lock:
                    if txt.startswith("SET:") and txt[4:] in ("IDLE", "RUN", "STOP"):
                        self.state = txt[4:]
                    st = self.state
                conn.sendall((st + "\n").encode("ascii"))
            except Exception:
                pass
            finally:
                conn.close()

    def set(self, st):
        with self.lock:
            self.state = st

    def close(self):
        self.stop_evt.set()
        try:
            self.sock.close()
        except Exception:
            pass


def main():
    rcfg = json.loads(sys.argv[1])
    whl_path = rcfg["whl_path"]
    assert hashlib.sha256(Path(whl_path).read_bytes()).hexdigest() == rcfg["expected_sha"]
    ws = Path(rcfg["ws_root"])
    cfg = json.loads((ws / "runs/pangu32p-big24l-r2/cfg.json").read_text(encoding="utf-8"))
    cfg["local_tmp_root"] = rcfg["local_tmp_root"]
    py_bin = rcfg["python_bin"]
    base_dir = Path(rcfg["run_root"])
    log_dir = base_dir / "logs"
    cap_dir = base_dir / "capture"
    meta_dir = base_dir / "meta"
    if base_dir.exists():
        shutil.rmtree(base_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    meta_dir.mkdir(parents=True, exist_ok=True)

    vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
    my_ip = _local_ip()
    if rcfg.get("auto_pick"):
        all_ips = [my_ip if i == 0 else subprocess.run(_ssh(vc[i], "ip -4 -o addr show eth0"), capture_output=True, text=True, timeout=15).stdout.split()[3].split("/")[0] for i in range(len(vc))]
        dl = time.monotonic() + int(rcfg.get("wait_idle_s", 180))
        idxs, worker_ips, pre = None, None, {}
        while time.monotonic() < dl:
            st = _idle_and_tmp(all_ips)
            free_i = [i for i in range(len(vc)) if st.get(str(i), {}).get("ok") and st[str(i)].get("idle") == 8 and not st[str(i)].get("leftover")]
            if len(free_i) >= 4:
                idxs = free_i[:4]
                worker_ips = [all_ips[i] for i in idxs]
                pre = {str(k): st[str(i)] for k, i in enumerate(idxs)}
                break
            time.sleep(8)
        if not idxs:
            print("BE1"); print(json.dumps({"aborted": "no_4_idle_within_wait", "last_free_count": len(free_i)})); print("EE1"); return
    else:
        idxs = list(rcfg.get("worker_indices", [0, 1, 2, 3]))
        worker_ips = [my_ip if i == 0 else subprocess.run(_ssh(vc[i], "ip -4 -o addr show eth0"), capture_output=True, text=True, timeout=15).stdout.split()[3].split("/")[0] for i in idxs]
        pre = _idle_and_tmp(worker_ips)
        if not all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") for v in pre.values()):
            print("BE1"); print(json.dumps({"aborted": "not_idle", "idxs": idxs, "pre": pre})); print("EE1"); return
    w_inst = _install_verify(worker_ips, py_bin, whl_path)
    exp_ver = rcfg.get("expected_ver", "0.2.11")
    if not all(v.get("ok") and v.get("ver") == exp_ver and v.get("ll_size") == 67816 for v in w_inst.values()):
        print("BE1"); print(json.dumps({"aborted": "install_verify_fail", "w_inst": w_inst})); print("EE1"); return
    plib = str(w_inst["0"]["plib"])
    rt_sub = base_dir / "jobstart_hccl_sub.json"
    _slice_rt(idxs, rt_sub)

    buf_mb = int(rcfg["buf_mb"])
    sleep_ms = float(rcfg["sleep_ms"])
    ctl_port = _free_port(31710)
    hog_port = _free_port(31680)
    pangu_port = _free_port(31610)
    ctl_host = "localhost" if worker_ips[0] == my_ip else my_ip
    ctl = CtlServer(ctl_port, bind_host="localhost" if worker_ips[0] == my_ip else "")
    hog_procs = []
    hog_done = {}
    hog_ready = threading.Event()
    hog_ready_info = {}
    ascend_keys = ("LD_LIBRARY_PATH", "ASCEND_HOME_PATH", "ASCEND_TOOLKIT_HOME", "ASCEND_OPP_PATH", "ASCEND_CUSTOM_OPP_PATH", "ATB_HOME_PATH", "ASCEND_AICPU_PATH", "TOOLCHAIN_HOME", "PATH")
    aexp = [f"export {k}={shlex.quote(os.environ[k])}" for k in ascend_keys if os.environ.get(k)]
    lt = cfg["local_tmp_root"]

    def _kill_own_hogs():
        code = (
            "import os, signal, time\n"
            "me=os.getpid(); hit=[]\n"
            "for pid in os.listdir('/proc'):\n"
            "  if not pid.isdigit() or int(pid)==me: continue\n"
            "  try: c=open(f'/proc/{pid}/cmdline','rb').read().replace(b'\\x00',b' ').decode('utf-8','replace')\n"
            "  except OSError: continue\n"
            "  if 'txr_hog_exp1.py' in c: hit.append(int(pid))\n"
            "for p in hit:\n"
            "  try: os.kill(p, signal.SIGTERM)\n"
            "  except OSError: pass\n"
            "if hit:\n"
            "  time.sleep(1.0)\n"
            "  for p in hit:\n"
            "    try: os.kill(p, signal.SIGKILL)\n"
            "    except OSError: pass\n"
        )
        for ip in (worker_ips[0], worker_ips[1]):
            av = ["python3", "-B", "-"] if ip == my_ip else _ssh(ip, "python3 -B -")
            subprocess.run(av, input=code, capture_output=True, text=True, timeout=15)

    def _start_hog(role):
        ip = worker_ips[role]
        sc = f"{lt}/txr_hog_exp1.py"
        cmds = [f"{shlex.quote(py_bin)} -B {shlex.quote(sc)} {role} {lr} {worker_ips[0]} {hog_port} {buf_mb} {sleep_ms} 90 {ctl_port} {ctl_host} >{shlex.quote(f'{lt}/hog_e1_r{role}_d{lr}.log')} 2>&1 &" for lr in range(8)]
        lines = [
            "set -uo pipefail",
            "trap 'kill -TERM $(jobs -p) 2>/dev/null || true; sleep 0.5; kill -KILL $(jobs -p) 2>/dev/null || true' EXIT TERM INT",
            f"mkdir -p {shlex.quote(lt)}",
            "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || true",
            *aexp, "export HCCL_WHITELIST_DISABLE=1", "export HCCL_SOCKET_IFNAME=eth0", "export GLOO_SOCKET_IFNAME=eth0", "export HCCL_BUFFSIZE=64", "export HCCL_IF_BASE_PORT=48000", "export HCCL_HOST_SOCKET_PORT_RANGE=50000-51000", "export HCCL_NPU_SOCKET_PORT_RANGE=26666-27666",
            f"export ASCEND_PROCESS_LOG_PATH={shlex.quote(lt + '/plog_hog_e1')}",
            f"export PYTHONPYCACHEPREFIX={shlex.quote(lt + '/pyc_hog_e1')}",
            f"cat <<'EOF_TXR_H' > {shlex.quote(sc)}", HOG_PY, "EOF_TXR_H",
            *cmds,
            "rc=0", "for p in $(jobs -p); do wait $p || rc=$?; done", "exit $rc",
        ]
        av = ["bash", "-s"] if ip == my_ip else _ssh(ip, "bash -s")
        p = subprocess.Popen(av, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        p.stdin.write("\n".join(lines) + "\n")
        p.stdin.close()
        return p

    def _wait_hog_ready(timeout_s=45):
        code = f"import json; from pathlib import Path; p=Path({(lt + '/hog_e1_r0_d0.log')!r}); print(next((l for l in p.read_text(encoding='utf-8',errors='replace').splitlines() if 'HOGREADY=' in l), '')) if p.is_file() else print('')"
        dl = time.monotonic() + timeout_s
        while time.monotonic() < dl:
            av = ["python3", "-B", "-c", code] if worker_ips[0] == my_ip else _ssh(worker_ips[0], f"python3 -B -c {shlex.quote(code)}")
            r = subprocess.run(av, capture_output=True, text=True, timeout=15)
            for ln in (r.stdout or "").splitlines():
                if "HOGREADY=" in ln:
                    hog_ready_info.update(json.loads(ln.split("HOGREADY=", 1)[1].strip()))
                    hog_ready.set()
                    return True
            time.sleep(0.5)
        return False

    hog_log_tail = ""
    try:
        hog_procs = [_start_hog(0), _start_hog(1)]
        if not _wait_hog_ready(45):
            print("BE1"); print(json.dumps({"aborted": "hog_ready_timeout"})); print("EE1"); return

        psrc = cfg["pangu_source"]
        base_py = os.environ.get("PYTHONPATH", "")
        full_py = f"{psrc}:{base_py}" if base_py else psrc
        extra_args = list(cfg["pangu_args"]) + [
            "--train-iters", "17", "--seed", "42", "--log-interval", "1",
            "--enable-tilexr", "--tilexr-capture-dir", str(cap_dir), "--tilexr-probe-step-every", "1",
        ]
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
            EXP1_WRAPPER,
            "sys.argv=['PanGu.entrypoints.pretrain_omni']+sys.argv[1:]",
            "runpy.run_module('PanGu.entrypoints.pretrain_omni',run_name='__main__')",
        ])
        abort_evt = threading.Event()
        t0 = time.monotonic()

        def launch_pg(it):
            nr, ip = it
            lf = log_dir / f"node{nr}.log"
            plog = f"{lt}/plog/exp1_n{nr}"
            pyc = f"{lt}/pyc/exp1_n{nr}"
            lpy = f"{lt}/launch_exp1_n{nr}.py"
            lines = [
                "set -uo pipefail",
                f"mkdir -p {plog!r} {pyc!r} {str(log_dir)!r} {str(meta_dir)!r}",
                "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || true",
                *aexp, f"cd {psrc!r}",
                *[f"unset {k} || true" for k in ENV_UNSET],
                f"export PYTHONPATH={full_py!r}:\"${{PYTHONPATH:-}}\"",
                f"export PYTHONPYCACHEPREFIX={pyc!r}",
                f"export ASCEND_PROCESS_LOG_PATH={plog!r}",
                f"export RANK_TABLE_FILE={str(rt_sub)!r}",
                "export HCCL_DETERMINISTIC=true", "export TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1",
                "export HCCL_WHITELIST_DISABLE=1", "export GLOO_SOCKET_IFNAME=eth0",
                "export HCCL_SOCKET_IFNAME=eth0", "export CUDA_DEVICE_MAX_CONNECTIONS=1",
                f"cat <<'EOF_TXR_L' > {lpy!r}", lpy_body, "EOF_TXR_L",
                f"export LD_PRELOAD={plib!r}",
                f"export TXR_HOG_CTL_HOST={shlex.quote(ctl_host)}",
                f"export TXR_HOG_CTL_PORT={ctl_port}",
                f"export TXR_E1_META_DIR={shlex.quote(str(meta_dir))}",
                "export PYTHONUNBUFFERED=1",
                f"torchrun --nnodes=4 --nproc_per_node=8 --node_rank={nr} --master_addr={worker_ips[0]} --master_port={pangu_port} {shlex.quote(lpy)} " + " ".join(shlex.quote(str(x)) for x in extra_args) + f" >{shlex.quote(str(lf))} 2>&1",
                "exit $?",
            ]
            av = ["bash", "-s"] if ip == my_ip else _ssh(ip, "bash -s")
            p = subprocess.Popen(av, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
            p.stdin.write("\n".join(lines) + "\n")
            p.stdin.close()
            dl = time.monotonic() + 300
            rc = 0
            while p.poll() is None:
                if abort_evt.is_set() or time.monotonic() > dl:
                    rc = 124 if time.monotonic() > dl else 125
                    try:
                        os.killpg(p.pid, signal.SIGTERM)
                    except OSError:
                        pass
                    time.sleep(1.5)
                    try:
                        os.killpg(p.pid, signal.SIGKILL)
                    except OSError:
                        pass
                    break
                time.sleep(0.5)
            rc = p.returncode if rc == 0 else rc
            if rc != 0:
                abort_evt.set()
            return str(nr), rc

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            node_rcs = dict(ex.map(launch_pg, list(enumerate(worker_ips))))
        wall_s = round(time.monotonic() - t0, 2)
    finally:
        ctl.set("STOP")
        time.sleep(0.5)
        for p in hog_procs:
            if p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGTERM)
                except OSError:
                    pass
        time.sleep(1.5)
        for p in hog_procs:
            if p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except OSError:
                    pass
        ctl.close()
        _kill_own_hogs()
        # Forward remote CtlServer TCP traffic when worker_ips[0] is not local worker-0
        code_hd = f"import pathlib; p=pathlib.Path({(lt + '/hog_e1_r0_d0.log')!r}); print(p.read_text(encoding='utf-8',errors='replace')[-1500:]) if p.is_file() else print('')"
        av_hd = ["python3", "-B", "-c", code_hd] if worker_ips[0] == my_ip else _ssh(worker_ips[0], f"python3 -B -c {shlex.quote(code_hd)}")
        r_hd = subprocess.run(av_hd, capture_output=True, text=True, timeout=15)
        hog_log_tail = (r_hd.stdout or "").strip()[-1200:]
        for ln in (r_hd.stdout or "").splitlines():
            if "HOGDONE=" in ln:
                hog_done = json.loads(ln.split("HOGDONE=", 1)[1].strip())

    time.sleep(2.5)
    segs = _analyze_segs_on(worker_ips[0], my_ip, cap_dir, py_bin) if all(v == 0 for v in node_rcs.values()) else []
    it_ms = _parse_times_losses(log_dir)
    mp = meta_dir / "exp1_r0.json"
    rm = json.loads(mp.read_text(encoding="utf-8")) if mp.is_file() else None
    post = _idle_and_tmp(worker_ips)
    out = {
        "worker_indices": idxs, "node_rcs": node_rcs, "wall_s": wall_s, "buf_mb": buf_mb, "sleep_ms": sleep_ms,
        "hog_ready": hog_ready_info, "hog_done": hog_done, "hog_log_tail": hog_log_tail,
        "iter_ms": {str(k): round(v, 1) for k, v in sorted(it_ms.items())},
        "wrapper_r0": rm, "segs": segs, "cap_dir": str(cap_dir), "post_idle": post,
    }
    (base_dir / "exp1_summary.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    # Compact analyze_hccl for stdout < 28 KB
    for s in out.get("segs", []):
        hc = s.get("analyze_hccl") or {}
        if isinstance(hc.get("summary"), dict):
            hc["summary"] = {k: (f"list[{len(v)}]" if isinstance(v, list) else f"dict[{len(v)}]" if isinstance(v, dict) else v) for k, v in list(hc["summary"].items())[:8]}
        if isinstance(hc.get("top_family"), dict):
            tf = hc["top_family"]
            hc["top_family"] = {k: tf[k] for k in ("family", "count", "max_gap_ns", "median_gap_ns", "rank", "op", "p95_ns", "max_ns", "median_ns", "step") if k in tf}
    print("BE1"); print(json.dumps(out)); print("EE1")


if __name__ == "__main__":
    main()
'''


def _clean(t: object, lim: int = 300) -> str:
    s = CTRL_RE.sub("?", str(t).replace("\r\n", "\n").replace("\r", "\n"))
    return s if len(s) <= lim else s[:lim] + "...[trunc]"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--args-file", required=True)
    args = json.loads(Path(ap.parse_args().args_file).read_text(encoding="utf-8"))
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
        input=REMOTE_EXP1.encode("utf-8"), capture_output=True, timeout=600, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BE1\n" in so and "\nEE1" in so:
        sys.stdout.write(so.split("BE1\n", 1)[1].split("\nEE1", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
