#!/usr/bin/env python3
"""Experiment 2: v0.2.11+ 20 ms Host Launch Skew anti-false-positive drill (zero bandwidth hog).

4 distinct phases in one 22-iter PanGu 32P job (core3 [0,1,4] + init_flags=32, segment_steps=5, segment_keep=6):
  seg 0 (steps  1.. 5): 0 ms clean baseline
  seg 1 (steps  6..10): 2a - rank 0 sleeps 20 ms in ProbeStepGate.on_step_begin before step work
  seg 2 (steps 11..15): 2b - rank 0 sleeps 20 ms right before LinkCheckSession.run_tier1 active probe
  seg 3 (steps 16..20): 0 ms clean recovery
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

REMOTE_EXP2 = r'''#!/usr/bin/env python3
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

EXP2_WRAPPER = r"""
import json as _txr_json, os as _txr_os, time as _txr_time
from pathlib import Path as _txr_Path
import tilexr_straggler as _txr_pkg
import tilexr_straggler.training as _txr_tr
import tilexr_straggler.segments as _txr_sg
import tilexr_straggler.probe_gate as _txr_pg
import tilexr_straggler.link_check as _txr_lc

_TXR_META_DIR = _txr_Path(_txr_os.environ["TXR_E2_META_DIR"])
_TXR_INJ = []

_orig_ts = _txr_tr.training_session
def _wrap_ts(*args, **kwargs):
    kwargs["segment_steps"] = 5
    kwargs["segment_keep"] = 6
    kwargs.pop("link_check_profile", None)
    return _orig_ts(*args, **kwargs)
_txr_tr.training_session = _wrap_ts
_txr_pkg.training_session = _wrap_ts

_orig_osb = _txr_pg.ProbeStepGate.on_step_begin
def _wrap_osb(self, step):
    rv = _orig_osb(self, step)
    seg = getattr(self, "_segments", None)
    w = getattr(seg, "window", None) if seg is not None else None
    if getattr(w, "rank", None) == 0 and 6 <= int(step) <= 10:
        _txr_time.sleep(0.020)
        _TXR_INJ.append({"kind": "2a_train_step", "step": int(step), "sleep_ms": 20.0})
    return rv
_txr_pg.ProbeStepGate.on_step_begin = _wrap_osb

_orig_t1 = _txr_lc.LinkCheckSession.run_tier1
def _wrap_t1(self, window, step, segment_dir=None):
    seg_name = _txr_Path(segment_dir).name if segment_dir is not None else ""
    if int(self.domain_plan.domain_rank) == 0 and seg_name == "00000002":
        _txr_time.sleep(0.020)
        _TXR_INJ.append({"kind": "2b_probe_boundary", "step": int(step), "seg": seg_name, "sleep_ms": 20.0})
    return _orig_t1(self, window, step, segment_dir=segment_dir)
_txr_lc.LinkCheckSession.run_tier1 = _wrap_t1

_orig_shutdown = _txr_sg.Segments.shutdown
def _wrap_shutdown(self, *args, **kwargs):
    rv = _orig_shutdown(self, *args, **kwargs)
    if self.window.rank == 0:
        _TXR_META_DIR.mkdir(parents=True, exist_ok=True)
        (_TXR_META_DIR / "exp2_r0.json").write_text(_txr_json.dumps({"injections": _TXR_INJ, "dyn_events": list(self.window._clock_info.get("dynamic_events") or [])}), encoding="utf-8")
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
        f"c=subprocess.run([{py_bin!r},'-B','-c','import hashlib,json,importlib.metadata as md,tilexr_straggler; from tilexr_straggler._libs import probe_lib_path; from pathlib import Path; ld=Path(tilexr_straggler.__file__).parent/\"lib\"; ll=ld/\"libtilexr-link.so\"; print(json.dumps({{\"ver\":md.version(\"tilexr-straggler\"),\"ll_size\":ll.stat().st_size,\"plib\":str(probe_lib_path())}}))'],capture_output=True,text=True,timeout=20)\n"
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


def _parse_times(log_dir: Path):
    for name in ("node3.log", "node2.log", "node1.log", "node0.log"):
        lp = log_dir / name
        if not lp.is_file():
            continue
        it_ms = {}
        for ln in lp.read_text(encoding="utf-8", errors="replace").splitlines():
            mi = ITER_RE.search(ln)
            if mi:
                mt = re.search(r"elapsed time per iteration \(ms\)\s*:\s*([0-9.eE+-]+)", ln)
                if mt:
                    it_ms[int(mi.group(1))] = float(mt.group(1))
        if it_ms:
            return it_ms
    return {}


def _analyze_segs_on(host_ip: str, my_ip: str, cap_dir: Path, py_bin: str):
    code = (
        "import json, shlex, statistics, subprocess, sys\nfrom pathlib import Path\n"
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
        "    al = smat_us = skew_r0_us = None; layer_med_us = {}\n"
        "    if lsums:\n"
        "      r = subprocess.run(['bash','-c',f'export PATH={shlex.quote(py_dir)}:$PATH; tilexr-straggler analyze-link {shlex.quote(str(sd))}'],capture_output=True,text=True,timeout=60)\n"
        "      so = (r.stdout or '').replace('\\r',''); idx = so.find('{')\n"
        "      if r.returncode == 0 and idx >= 0:\n"
        "        pj = json.loads(so[idx:]); d0 = (pj.get('domains') or [{}])[0]; an = d0.get('analysis') or {}\n"
        "        al = {'status':pj.get('status'),'healthy':pj.get('healthy'),'fault_class':an.get('fault_class'),'suspects':an.get('suspects'),'evidence':an.get('evidence')}\n"
        "      reps, srvs = [], None\n"
        "      for f in lsums:\n"
        "        d = json.loads(f.read_text(encoding='utf-8'))\n"
        "        if srvs is None: srvs = d.get('server_of_domain_rank')\n"
        "        reps.extend(d.get('ranks') or [])\n"
        "      if srvs:\n"
        "        meta, ebl, skbl = _layer_edges_and_skew(reps)\n"
        "        for lid, edges in ebl.items(): layer_med_us[meta[lid]['name']] = round(statistics.median(edges.values()) / 1e3, 1)\n"
        "        skew_r0_us = {meta[lid]['name']: round(sk.get(0, 0.0) / 1e3, 1) for lid, sk in skbl.items()}\n"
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
        "    out.append({'seg': sd.name, 'steps': sj.get('steps'), 'n_lsums': len(lsums), 'analyze_link': al, 'layer_med_us': layer_med_us, 'skew_r0_us': skew_r0_us, 'smat_32p_us': smat_us, 'analyze_hccl': hs})\n"
        "print('BA'); print(json.dumps(out)); print('EA')\n"
    )
    av = [py_bin, "-B", "-", str(cap_dir), py_bin] if host_ip == my_ip else _ssh(host_ip, f"{shlex.quote(py_bin)} -B - {shlex.quote(str(cap_dir))} {shlex.quote(py_bin)}")
    r = subprocess.run(av, input=code, capture_output=True, text=True, timeout=300)
    so = (r.stdout or "").replace("\r", "")
    if "BA\n" in so and "\nEA" in so:
        return json.loads(so.split("BA\n", 1)[1].split("\nEA", 1)[0].strip())
    return [{"err": "analyze_failed", "rc": r.returncode}]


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
            print("BE2"); print(json.dumps({"aborted": "no_4_idle_within_wait", "last_free_count": len(free_i)})); print("EE2"); return
    else:
        idxs = list(rcfg.get("worker_indices", [0, 1, 2, 3]))
        worker_ips = [my_ip if i == 0 else subprocess.run(_ssh(vc[i], "ip -4 -o addr show eth0"), capture_output=True, text=True, timeout=15).stdout.split()[3].split("/")[0] for i in idxs]
        pre = _idle_and_tmp(worker_ips)
        if not all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") for v in pre.values()):
            print("BE2"); print(json.dumps({"aborted": "not_idle", "idxs": idxs, "pre": pre})); print("EE2"); return
    w_inst = _install_verify(worker_ips, py_bin, whl_path)
    exp_ver = rcfg.get("expected_ver", "0.2.11")
    if not all(v.get("ok") and v.get("ver") == exp_ver and v.get("ll_size") == 67816 for v in w_inst.values()):
        print("BE2"); print(json.dumps({"aborted": "install_verify_fail", "w_inst": w_inst})); print("EE2"); return
    plib = str(w_inst["0"]["plib"])
    rt_sub = base_dir / "jobstart_hccl_sub.json"
    _slice_rt(idxs, rt_sub)

    psrc = cfg["pangu_source"]
    base_py = os.environ.get("PYTHONPATH", "")
    full_py = f"{psrc}:{base_py}" if base_py else psrc
    ascend_keys = ("LD_LIBRARY_PATH", "ASCEND_HOME_PATH", "ASCEND_TOOLKIT_HOME", "ASCEND_OPP_PATH", "ASCEND_CUSTOM_OPP_PATH", "ATB_HOME_PATH", "ASCEND_AICPU_PATH", "TOOLCHAIN_HOME", "PATH")
    aexp = [f"export {k}={shlex.quote(os.environ[k])}" for k in ascend_keys if os.environ.get(k)]
    port = _free_port(31760)
    extra_args = list(cfg["pangu_args"]) + [
        "--train-iters", "22", "--seed", "42", "--log-interval", "1",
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
        EXP2_WRAPPER,
        "sys.argv=['PanGu.entrypoints.pretrain_omni']+sys.argv[1:]",
        "runpy.run_module('PanGu.entrypoints.pretrain_omni',run_name='__main__')",
    ])
    lt = cfg["local_tmp_root"]
    abort_evt = threading.Event()
    t0 = time.monotonic()

    def launch_pg(it):
        nr, ip = it
        lf = log_dir / f"node{nr}.log"
        plog = f"{lt}/plog/exp2_n{nr}"
        pyc = f"{lt}/pyc/exp2_n{nr}"
        lpy = f"{lt}/launch_exp2_n{nr}.py"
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
            f"export TXR_E2_META_DIR={shlex.quote(str(meta_dir))}",
            "export PYTHONUNBUFFERED=1",
            f"torchrun --nnodes=4 --nproc_per_node=8 --node_rank={nr} --master_addr={worker_ips[0]} --master_port={port} {shlex.quote(lpy)} " + " ".join(shlex.quote(str(x)) for x in extra_args) + f" >{shlex.quote(str(lf))} 2>&1",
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
    time.sleep(2.5)
    segs = _analyze_segs_on(worker_ips[0], my_ip, cap_dir, py_bin) if all(v == 0 for v in node_rcs.values()) else []
    it_ms = _parse_times(log_dir)
    mp = meta_dir / "exp2_r0.json"
    rm = json.loads(mp.read_text(encoding="utf-8")) if mp.is_file() else None
    post = _idle_and_tmp(worker_ips)
    out = {
        "worker_indices": idxs, "node_rcs": node_rcs, "wall_s": wall_s,
        "iter_ms": {str(k): round(v, 1) for k, v in sorted(it_ms.items())},
        "wrapper_r0": rm, "segs": segs, "cap_dir": str(cap_dir), "post_idle": post,
    }
    (base_dir / "exp2_summary.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    for s in out.get("segs", []):
        hc = s.get("analyze_hccl") or {}
        if isinstance(hc.get("summary"), dict):
            hc["summary"] = {"n_keys": len(hc["summary"])}
        if isinstance(hc.get("top_family"), dict):
            tf = hc["top_family"]
            hc["top_family"] = {k: tf[k] for k in ("family", "count", "max_gap_ns", "median_gap_ns", "rank", "op", "p95_ns", "max_ns", "median_ns", "step") if k in tf}
    print("BE2"); print(json.dumps(out)); print("EE2")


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
        input=REMOTE_EXP2.encode("utf-8"), capture_output=True, timeout=600, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BE2\n" in so and "\nEE2" in so:
        sys.stdout.write(so.split("BE2\n", 1)[1].split("\nEE2", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
