#!/usr/bin/env python3
"""Gate B Exp 4+ (v0.2.12): live .trigger multi-round hot-reload (dyn-1/dyn-2) + persistent set_link_check_profile (core3->full7->off->tier2->reset)."""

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

REMOTE_E4P = r'''#!/usr/bin/env python3
import concurrent.futures
import hashlib
import json
import os
import shlex
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tarfile
import threading
import time
from pathlib import Path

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

WRAPPER_TMPL = r"""
import json as _txr_json, os as _txr_os
from pathlib import Path as _txr_Path
import tilexr_straggler as _txr_pkg
import tilexr_straggler.training as _txr_tr
import tilexr_straggler.segments as _txr_sg
import tilexr_straggler.link_check as _txr_lc

_TXR_META_DIR = _txr_Path(_txr_os.environ["TXR_E4_META_DIR"])
_TXR_SEG_STEPS = int(_txr_os.environ["TXR_E4_SEG_STEPS"])
_TXR_SEG_KEEP = int(_txr_os.environ["TXR_E4_SEG_KEEP"])
_TXR_PRIME_CNT = 0
_TXR_DESTROY_CNT = 0

_orig_prime = _txr_lc.CtypesLinkBackend.init_and_prime
def _wrap_prime(self, *args, **kwargs):
    global _TXR_PRIME_CNT
    _TXR_PRIME_CNT += 1
    return _orig_prime(self, *args, **kwargs)
_txr_lc.CtypesLinkBackend.init_and_prime = _wrap_prime

_orig_destroy = _txr_lc.CtypesLinkBackend.destroy
def _wrap_destroy(self, *args, **kwargs):
    global _TXR_DESTROY_CNT
    _TXR_DESTROY_CNT += 1
    rv = _orig_destroy(self, *args, **kwargs)
    try:
        if _txr_os.environ.get("RANK") == "0":
            _TXR_META_DIR.mkdir(parents=True, exist_ok=True)
            (_TXR_META_DIR / "exp4_close_r0.json").write_text(_txr_json.dumps({
                "prime_count": _TXR_PRIME_CNT,
                "destroy_count": _TXR_DESTROY_CNT,
            }), encoding="utf-8")
    except Exception:
        pass
    return rv
_txr_lc.CtypesLinkBackend.destroy = _wrap_destroy

_orig_ts = _txr_tr.training_session
def _wrap_ts(*args, **kwargs):
    kwargs["segment_steps"] = _TXR_SEG_STEPS
    kwargs["segment_keep"] = _TXR_SEG_KEEP
    kwargs.pop("link_check_profile", None)
    return _orig_ts(*args, **kwargs)
_txr_tr.training_session = _wrap_ts
_txr_pkg.training_session = _wrap_ts

_orig_shutdown = _txr_sg.Segments.shutdown
def _wrap_shutdown(self, *args, **kwargs):
    rv = _orig_shutdown(self, *args, **kwargs)
    if self.window.rank == 0:
        _TXR_META_DIR.mkdir(parents=True, exist_ok=True)
        (_TXR_META_DIR / "exp4_r0.json").write_text(_txr_json.dumps({
            "dyn_events": list(self.window._clock_info.get("dynamic_events") or []),
            "cal_len_end": len(self.window._clock_info.get("calibrations") or []),
            "gen_end": self.window._clock_info.get("generation"),
            "prime_count": _TXR_PRIME_CNT,
            "destroy_count": _TXR_DESTROY_CNT,
        }), encoding="utf-8")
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
    for p in range(start, start + 100):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("", p))
                return p
            except OSError:
                continue
    raise RuntimeError("no free port")

def _install_verify(ips, py_bin, whl_path: str, exp_ver: str):
    my_ip = _local_ip()
    code = (
        "import hashlib, json, subprocess, sys\n"
        f"r=subprocess.run([{py_bin!r},'-m','pip','install','--no-deps','--force-reinstall',{whl_path!r}],capture_output=True,text=True,timeout=120)\n"
        "if r.returncode!=0: print('BI'); print(json.dumps({'ok':False,'err':(r.stderr or '')[-180:]})); print('EI'); sys.exit(0)\n"
        f"c=subprocess.run([{py_bin!r},'-B','-c','import hashlib,json,importlib.metadata as md,tilexr_straggler; from tilexr_straggler._libs import probe_lib_path; from pathlib import Path; ld=Path(tilexr_straggler.__file__).parent/\"lib\"; po=ld/\"tilexr/kernels/tilexr_alltoall_a5_probe_kernel.o\"; print(json.dumps({{\"ver\":md.version(\"tilexr-straggler\"),\"ll_size\":(ld/\"libtilexr-link.so\").stat().st_size,\"po_sha12\":hashlib.sha256(po.read_bytes()).hexdigest()[:12],\"plib\":str(probe_lib_path())}}))'],capture_output=True,text=True,timeout=20)\n"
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

def _analyze_segs(cap_dir: Path):
    sroot = cap_dir / "segments"
    ident = next((p for p in sorted(sroot.iterdir()) if p.is_dir()), None) if sroot.is_dir() else None
    if ident is None:
        return []
    out = []
    for sd in sorted(p for p in ident.iterdir() if p.is_dir() and (p / "segment.json").is_file()):
        sj = json.loads((sd / "segment.json").read_text(encoding="utf-8"))
        tars = sorted(sd.glob("host_*.tar"))
        bin_bytes, dropped, sampled_out, gens = 0, 0, 0, set()
        for tp in tars:
            with tarfile.open(tp, "r:") as tf:
                for m in tf.getmembers():
                    if not m.isfile():
                        continue
                    raw = tf.extractfile(m).read()
                    if m.name.endswith(".bin"):
                        bin_bytes += len(raw)
                        if len(raw) >= 64 and raw[-17] == 0x84:
                            dr, so = struct.unpack_from("<QQ", raw, len(raw) - 16)
                            dropped += dr
                            sampled_out += so
                    elif m.name.endswith("clock.json"):
                        cj = json.loads(raw.decode("utf-8"))
                        if cj.get("generation") is not None:
                            gens.add(cj["generation"])
        lsums = sorted(sd.glob("host_*.link_summary.json"))
        ls_meta = None
        if lsums:
            d0 = json.loads(lsums[0].read_text(encoding="utf-8"))
            r0 = (d0.get("ranks") or [{}])[0]
            lnames = sorted(ld.get("name") for ld in (r0.get("layers") or {}).values())
            ls_meta = {"n_files": len(lsums), "format": d0.get("format"), "complete": d0.get("complete"), "tier": d0.get("tier"), "cmd_id": d0.get("cmd_id"), "layers": lnames}
        out.append({
            "seg": sd.name, "steps": sj.get("steps"), "sampling": sj.get("sampling"),
            "bin_bytes": bin_bytes, "dropped": dropped, "sampled_out": sampled_out,
            "gens": sorted(gens), "link_summary": ls_meta,
        })
    return out

def _analyze_segs_on(host_ip: str, my_ip: str, cap_dir: Path, py_bin: str):
    py_dir = str(Path(py_bin).parent)
    code = (
        "import json, shlex, struct, subprocess, sys, tarfile\nfrom pathlib import Path\n"
        f"cap_dir = Path({str(cap_dir)!r}); py_dir = {py_dir!r}\n"
        "sroot = cap_dir / 'segments'\n"
        "ident = next((p for p in sorted(sroot.iterdir()) if p.is_dir()), None) if sroot.is_dir() else None\n"
        "out = []\n"
        "if ident is not None:\n"
        "  for sd in sorted(p for p in ident.iterdir() if p.is_dir() and (p / 'segment.json').is_file()):\n"
        "    sj = json.loads((sd / 'segment.json').read_text(encoding='utf-8'))\n"
        "    tars = sorted(sd.glob('host_*.tar'))\n"
        "    bin_bytes, dropped, sampled_out, gens = 0, 0, 0, set()\n"
        "    for tp in tars:\n"
        "      with tarfile.open(tp, 'r:') as tf:\n"
        "        for m in tf.getmembers():\n"
        "          if not m.isfile(): continue\n"
        "          raw = tf.extractfile(m).read()\n"
        "          if m.name.endswith('.bin'):\n"
        "            bin_bytes += len(raw)\n"
        "            if len(raw) >= 64 and raw[-17] == 0x84:\n"
        "              dr, so = struct.unpack_from('<QQ', raw, len(raw) - 16); dropped += dr; sampled_out += so\n"
        "          elif m.name.endswith('clock.json'):\n"
        "            cj = json.loads(raw.decode('utf-8'))\n"
        "            if cj.get('generation') is not None: gens.add(cj['generation'])\n"
        "    lsums = sorted(sd.glob('host_*.link_summary.json'))\n"
        "    ls_meta = None; al = None\n"
        "    if lsums:\n"
        "      d0 = json.loads(lsums[0].read_text(encoding='utf-8')); r0 = (d0.get('ranks') or [{}])[0]\n"
        "      lnames = sorted(ld.get('name') for ld in (r0.get('layers') or {}).values())\n"
        "      ls_meta = {'n_files': len(lsums), 'format': d0.get('format'), 'complete': d0.get('complete'), 'tier': d0.get('tier'), 'cmd_id': d0.get('cmd_id'), 'layers': lnames}\n"
        "      rr = subprocess.run(['bash', '-c', f'export PATH={shlex.quote(py_dir)}:$PATH; tilexr-straggler analyze-link {shlex.quote(str(sd))}'], capture_output=True, text=True, timeout=60)\n"
        "      if rr.returncode == 0:\n"
        "        po = json.loads(rr.stdout.strip()); dm0 = (po.get('domains') or [{}])[0]; an = dm0.get('analysis') or {}\n"
        "        al = {'status': po.get('status'), 'healthy': po.get('healthy'), 'fault_class': an.get('fault_class'), 'suspects': an.get('suspects')}\n"
        "      else: al = {'rc': rr.returncode}\n"
        "    out.append({'seg': sd.name, 'steps': sj.get('steps'), 'sampling': sj.get('sampling'), 'bin_bytes': bin_bytes, 'dropped': dropped, 'sampled_out': sampled_out, 'gens': sorted(gens), 'link_summary': ls_meta, 'analyze_link': al})\n"
        "print('BA'); print(json.dumps(out)); print('EA')\n"
    )
    av = [py_bin, "-B", "-"] if host_ip == my_ip else _ssh(host_ip, f"{shlex.quote(py_bin)} -B -")
    r = subprocess.run(av, input=code, capture_output=True, text=True, timeout=180)
    so = (r.stdout or "").replace("\r", "")
    if "BA\n" in so and "\nEA" in so:
        return json.loads(so.split("BA\n", 1)[1].split("\nEA", 1)[0].strip())
    return []

def _run_case(tag, seg_steps, seg_keep, train_iters, trig_seq, base_dir, cfg, worker_ips, my_ip, py_bin, plib, rt_sub, port_base):
    cdir = base_dir / tag
    log_dir = cdir / "logs"
    cap_dir = cdir / "capture"
    meta_dir = cdir / "meta"
    if cdir.exists():
        shutil.rmtree(cdir)
    log_dir.mkdir(parents=True, exist_ok=True)
    meta_dir.mkdir(parents=True, exist_ok=True)

    stop_w_file = cdir / ".watch_stop"
    watch_log = cdir / "watch_evts.json"
    if stop_w_file.exists():
        stop_w_file.unlink()
    t0 = time.monotonic()

    # Run the .trigger watcher directly on rank-0's node (worker_ips[0]) to eliminate cross-node NFS dentry lag.
    watch_code = (
        "import json, os, time\nfrom pathlib import Path\n"
        f"cap_dir = Path({str(cap_dir)!r}); stop_f = Path({str(stop_w_file)!r}); out_f = Path({str(watch_log)!r})\n"
        f"trig_seq = {trig_seq!r}; t0 = time.monotonic(); evts = []; idx = 0\n"
        "tf = cap_dir / '.trigger'; tmp = cap_dir / '.trigger.tmp'\n"
        "while not stop_f.exists() and idx < len(trig_seq):\n"
        "  wait_seg, cmd_name, payload = trig_seq[idx]\n"
        "  ready = False\n"
        "  if wait_seg is None:\n"
        "    ready = cap_dir.is_dir()\n"
        "  else:\n"
        "    sr = cap_dir / 'segments'\n"
        "    if sr.is_dir():\n"
        "      for d in sr.iterdir():\n"
        "        if d.is_dir() and (d / f'{wait_seg:08d}' / 'segment.json').is_file():\n"
        "          ready = True; break\n"
        "  if ready:\n"
        "    tmp.write_text(json.dumps(payload), encoding='utf-8')\n"
        "    os.replace(str(tmp), str(tf))\n"
        "    evts.append({'cmd': cmd_name, 'after_seg': wait_seg, 'wall_s': round(time.monotonic() - t0, 3)})\n"
        "    idx += 1; continue\n"
        "  time.sleep(0.05)\n"
        "out_f.write_text(json.dumps(evts), encoding='utf-8')\n"
        "print('BW'); print(json.dumps(evts)); print('EW')\n"
    )
    w_av = ["python3", "-B", "-"] if worker_ips[0] == my_ip else _ssh(worker_ips[0], "python3 -B -")
    w_proc = subprocess.Popen(w_av, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
    w_proc.stdin.write(watch_code)
    w_proc.stdin.close()

    psrc = cfg["pangu_source"]
    base_py = os.environ.get("PYTHONPATH", "")
    full_py = f"{psrc}:{base_py}" if base_py else psrc
    ascend_keys = ("LD_LIBRARY_PATH", "ASCEND_HOME_PATH", "ASCEND_TOOLKIT_HOME", "ASCEND_OPP_PATH", "ASCEND_CUSTOM_OPP_PATH", "ATB_HOME_PATH", "ASCEND_AICPU_PATH", "TOOLCHAIN_HOME", "PATH")
    aexp = [f"export {k}={shlex.quote(os.environ[k])}" for k in ascend_keys if os.environ.get(k)]
    port = _free_port(port_base)
    extra_args = list(cfg["pangu_args"]) + [
        "--train-iters", str(train_iters), "--seed", "42", "--log-interval", "1",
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
        WRAPPER_TMPL,
        "sys.argv=['PanGu.entrypoints.pretrain_omni']+sys.argv[1:]",
        "runpy.run_module('PanGu.entrypoints.pretrain_omni',run_name='__main__')",
    ])
    lt = cfg["local_tmp_root"]
    abort_evt = threading.Event()

    def launch(it):
        nr, ip = it
        lf = log_dir / f"node{nr}.log"
        plog = f"{lt}/plog/{tag}_n{nr}"
        pyc = f"{lt}/pyc/{tag}_n{nr}"
        lpy = f"{lt}/launch_{tag}_n{nr}.py"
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
            f"export TXR_E4_META_DIR={shlex.quote(str(meta_dir))}",
            f"export TXR_E4_SEG_STEPS={seg_steps}",
            f"export TXR_E4_SEG_KEEP={seg_keep}",
            "export PYTHONUNBUFFERED=1",
            f"torchrun --nnodes=4 --nproc_per_node=8 --node_rank={nr} --master_addr={worker_ips[0]} --master_port={port} {shlex.quote(lpy)} " + " ".join(shlex.quote(str(x)) for x in extra_args) + f" >{shlex.quote(str(lf))} 2>&1",
            "exit $?",
        ]
        av = ["bash", "-s"] if ip == my_ip else _ssh(ip, "bash -s")
        p = subprocess.Popen(av, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        p.stdin.write("\n".join(lines) + "\n")
        p.stdin.close()
        dl = time.monotonic() + 360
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
        node_rcs = dict(ex.map(launch, list(enumerate(worker_ips))))
    try:
        av_s = ["bash", "-c", f"touch {shlex.quote(str(stop_w_file))}"] if worker_ips[0] == my_ip else _ssh(worker_ips[0], f"touch {shlex.quote(str(stop_w_file))}")
        subprocess.run(av_s, capture_output=True, text=True, timeout=10)
    except Exception:
        pass
    trig_evts = []
    try:
        w_proc.wait(timeout=8)
        wso = (w_proc.stdout.read() or "").replace("\r", "")
        if "BW\n" in wso and "\nEW" in wso:
            trig_evts = json.loads(wso.split("BW\n", 1)[1].split("\nEW", 1)[0].strip())
    except subprocess.TimeoutExpired:
        try:
            os.killpg(w_proc.pid, signal.SIGKILL)
        except OSError:
            pass
    try:
        w_proc.stdout.close()
        w_proc.stderr.close()
    except Exception:
        pass
    wall_s = round(time.monotonic() - t0, 2)
    time.sleep(2.5)
    if not trig_evts and watch_log.is_file():
        trig_evts = json.loads(watch_log.read_text(encoding="utf-8"))
    segs = _analyze_segs_on(worker_ips[0], my_ip, cap_dir, py_bin) if all(v == 0 for v in node_rcs.values()) else []
    mp = meta_dir / "exp4_r0.json"
    cp = meta_dir / "exp4_close_r0.json"
    rm = json.loads(mp.read_text(encoding="utf-8")) if mp.is_file() else None
    if rm is not None and cp.is_file():
        rm["close_counts"] = json.loads(cp.read_text(encoding="utf-8"))
    return {
        "tag": tag, "node_rcs": node_rcs, "wall_s": wall_s, "trig_events": trig_evts,
        "exit_trigger_txt": (cap_dir / ".trigger").read_text(encoding="utf-8") if (cap_dir / ".trigger").is_file() else None,
        "wrapper_r0": rm, "segs": segs, "cap_dir": str(cap_dir),
    }

def main():
    rcfg = json.loads(sys.argv[1])
    whl_path = rcfg["whl_path"]
    assert hashlib.sha256(Path(whl_path).read_bytes()).hexdigest() == rcfg["expected_sha"]
    ws = Path(rcfg["ws_root"])
    cfg = json.loads((ws / "runs/pangu32p-big24l-r2/cfg.json").read_text(encoding="utf-8"))
    cfg["local_tmp_root"] = rcfg["local_tmp_root"]
    py_bin = rcfg["python_bin"]
    base_dir = Path(rcfg["run_root"])
    base_dir.mkdir(parents=True, exist_ok=True)
    idxs = list(rcfg.get("worker_indices", [0, 1, 2, 3]))
    vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
    my_ip = _local_ip()
    worker_ips = [my_ip if i == 0 else subprocess.run(_ssh(vc[i], "ip -4 -o addr show eth0"), capture_output=True, text=True, timeout=15).stdout.split()[3].split("/")[0] for i in idxs]
    pre = _idle_and_tmp(worker_ips)
    if not all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") for v in pre.values()):
        print("BE4P"); print(json.dumps({"aborted": "not_idle", "idxs": idxs, "pre": pre})); print("EE4P"); return
    w_inst = _install_verify(worker_ips, py_bin, whl_path, rcfg.get("expected_ver", "0.2.12"))
    if not all(v.get("ok") and v.get("ver") == rcfg.get("expected_ver", "0.2.12") and v.get("po_sha12") == rcfg["expected_po_sha12"] for v in w_inst.values()):
        print("BE4P"); print(json.dumps({"aborted": "install_verify_fail", "w_inst": w_inst})); print("EE4P"); return
    plib = str(w_inst["0"]["plib"])
    rt_sub = base_dir / "jobstart_hccl_sub.json"
    _slice_rt(idxs, rt_sub)

    out = {"worker_indices": idxs, "w_inst_0": w_inst.get("0")}
    # Case 1: dyn-1 + dyn-2 + dedup
    dyn_seq = [
        (None, "dyn-1", {"cmd_id": "dyn-1", "actions": ["set_sampling", "link_check"], "params": {"set_sampling": {"sample_stride": 1, "sample_keep_first": 16, "for_sampled_steps": 5}, "link_check": {"mode": "missing_diag", "rounds": 2}}}),
        (1, "dyn-2", {"cmd_id": "dyn-2", "actions": ["link_check", "recalibrate"], "params": {"link_check": {"port": "clos6", "layer": "32P", "rounds": 3}}}),
    ]
    out["case_dyn"] = _run_case("exp4_dyn", 6, 6, 25, dyn_seq, base_dir, cfg, worker_ips, my_ip, py_bin, plib, rt_sub, 31810)
    # Wait for nodes cleanly between case_dyn and case_profile
    time.sleep(1.5)

    # Case 2: set_link_check_profile persistent hot-switch core3 -> p-off (dedup next seg) -> p-full7 (reuse handle) -> p-reset -> p-t2
    prof_seq = [
        (0, "p-off", {"cmd_id": "p-off", "actions": ["set_link_check_profile"], "params": {"set_link_check_profile": {"profile": "off"}}}),
        (2, "p-full7", {"cmd_id": "p-full7", "actions": ["set_link_check_profile"], "params": {"set_link_check_profile": {"profile": "full7"}}}),
        (3, "p-reset", {"cmd_id": "p-reset", "actions": ["set_link_check_profile"], "params": {"set_link_check_profile": {"profile": "reset"}}}),
        (4, "p-t2", {"cmd_id": "p-t2", "actions": ["link_check"], "params": {"link_check": {"port": "clos6", "layer": "32P", "rounds": 2}}}),
    ]
    out["case_profile"] = _run_case("exp4_profile", 5, 10, 32, prof_seq, base_dir, cfg, worker_ips, my_ip, py_bin, plib, rt_sub, 31850)
    if rcfg.get("f2_cap_dir"):
        out["f2_analyze_on_w0"] = _analyze_segs_on(worker_ips[0], my_ip, Path(rcfg["f2_cap_dir"]), py_bin)
    out["post_idle"] = _idle_and_tmp(worker_ips)
    (base_dir / "exp4p_summary.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("BE4P"); print(json.dumps(out)); print("EE4P")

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
        input=REMOTE_E4P.encode("utf-8"), capture_output=True, timeout=900, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BE4P\n" in so and "\nEE4P" in so:
        sys.stdout.write(so.split("BE4P\n", 1)[1].split("\nEE4P", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
