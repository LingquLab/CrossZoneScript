#!/usr/bin/env python3
"""Experiment 4: v0.2.11+ live .trigger multi-round hot-reload drill (dyn-1 + dyn-2 + idempotent dedup).

Default zero-arg training_session (core3 [0,1,4] + init_flags=32), segment_steps=6, segment_keep=6, train_iters=25:
  seg 0 [ 1.. 6]: dyn-1 -> set_sampling(1,16,5) + link_check(missing_diag, rounds=2)
  seg 1 [ 7..11]: auto-closes early after 5 sampled steps (sampled_out=0), restores (5,8)
  seg 2 [12..17]: dyn-2 -> recalibrate + link_check(port=clos6, layer=32P, rounds=3), leaves .trigger as dyn-2
  seg 3 [18..23]: same cmd_id=dyn-2 deduplicated -> reverts to default Tier 1 core3 [0,1,4]
  seg 4 [24..25]: tail allow_control=False clean exit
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

REMOTE_EXP4 = r'''#!/usr/bin/env python3
import concurrent.futures
import hashlib
import json
import os
import re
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

EXP4_WRAPPER = r"""
import json as _txr_json, os as _txr_os
from pathlib import Path as _txr_Path
import tilexr_straggler as _txr_pkg
import tilexr_straggler.training as _txr_tr
import tilexr_straggler.segments as _txr_sg

_TXR_META_DIR = _txr_Path(_txr_os.environ["TXR_E4_META_DIR"])

_orig_ts = _txr_tr.training_session
def _wrap_ts(*args, **kwargs):
    kwargs["segment_steps"] = 6
    kwargs["segment_keep"] = 6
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
        "import json, subprocess, sys\n"
        f"r=subprocess.run([{py_bin!r},'-m','pip','install','--no-deps','--force-reinstall',{whl_path!r}],capture_output=True,text=True,timeout=120)\n"
        "if r.returncode!=0: print('BI'); print(json.dumps({'ok':False,'err':(r.stderr or '')[-180:]})); print('EI'); sys.exit(0)\n"
        f"c=subprocess.run([{py_bin!r},'-B','-c','import json,importlib.metadata as md,tilexr_straggler; from tilexr_straggler._libs import probe_lib_path; from pathlib import Path; ld=Path(tilexr_straggler.__file__).parent/\"lib\"; print(json.dumps({{\"ver\":md.version(\"tilexr-straggler\"),\"ll_size\":(ld/\"libtilexr-link.so\").stat().st_size,\"plib\":str(probe_lib_path())}}))'],capture_output=True,text=True,timeout=20)\n"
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
        bin_bytes, dropped, sampled_out, gens, bin_events_hint = 0, 0, 0, set(), 0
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
            "seg": sd.name, "steps": sj.get("steps"), "sampling": sj.get("sampling"), "cmd_id": sj.get("cmd_id"),
            "bin_bytes": bin_bytes, "dropped": dropped, "sampled_out": sampled_out,
            "gens": sorted(gens), "link_summary": ls_meta,
        })
    return out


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
            print("BE4"); print(json.dumps({"aborted": "no_4_idle_within_wait", "last_free_count": len(free_i)})); print("EE4"); return
    else:
        idxs = list(rcfg.get("worker_indices", [0, 1, 2, 3]))
        worker_ips = [my_ip if i == 0 else subprocess.run(_ssh(vc[i], "ip -4 -o addr show eth0"), capture_output=True, text=True, timeout=15).stdout.split()[3].split("/")[0] for i in idxs]
        pre = _idle_and_tmp(worker_ips)
        if not all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") for v in pre.values()):
            print("BE4"); print(json.dumps({"aborted": "not_idle", "idxs": idxs, "pre": pre})); print("EE4"); return
    w_inst = _install_verify(worker_ips, py_bin, whl_path)
    if not all(v.get("ok") and v.get("ver") == "0.2.11" and v.get("ll_size") == 67816 for v in w_inst.values()):
        print("BE4"); print(json.dumps({"aborted": "install_verify_fail", "w_inst": w_inst})); print("EE4"); return
    plib = str(w_inst["0"]["plib"])
    rt_sub = base_dir / "jobstart_hccl_sub.json"
    _slice_rt(idxs, rt_sub)

    dyn1 = json.dumps({
        "cmd_id": "dyn-1",
        "actions": ["set_sampling", "link_check"],
        "params": {
            "set_sampling": {"sample_stride": 1, "sample_keep_first": 16, "for_sampled_steps": 5},
            "link_check": {"mode": "missing_diag", "rounds": 2},
        },
    })
    dyn2 = json.dumps({
        "cmd_id": "dyn-2",
        "actions": ["link_check", "recalibrate"],
        "params": {
            "link_check": {"port": "clos6", "layer": "32P", "rounds": 3},
        },
    })

    stop_w = threading.Event()
    trig_evts = []
    t0 = time.monotonic()

    def watch_e4():
        tf, tmp = cap_dir / ".trigger", cap_dir / ".trigger.tmp"
        stage = 0
        while not stop_w.is_set() and stage < 2:
            if stage == 0 and cap_dir.is_dir():
                tmp.write_text(dyn1, encoding="utf-8")
                os.replace(str(tmp), str(tf))
                trig_evts.append({"cmd": "dyn-1", "wall_s": round(time.monotonic() - t0, 3)})
                stage = 1
                continue
            if stage == 1:
                sr = cap_dir / "segments"
                if sr.is_dir():
                    for d in sr.iterdir():
                        if d.is_dir() and (d / "00000001" / "segment.json").is_file():
                            tmp.write_text(dyn2, encoding="utf-8")
                            os.replace(str(tmp), str(tf))
                            trig_evts.append({"cmd": "dyn-2", "wall_s": round(time.monotonic() - t0, 3)})
                            stage = 2
                            break
            stop_w.wait(0.05)

    psrc = cfg["pangu_source"]
    base_py = os.environ.get("PYTHONPATH", "")
    full_py = f"{psrc}:{base_py}" if base_py else psrc
    ascend_keys = ("LD_LIBRARY_PATH", "ASCEND_HOME_PATH", "ASCEND_TOOLKIT_HOME", "ASCEND_OPP_PATH", "ASCEND_CUSTOM_OPP_PATH", "ATB_HOME_PATH", "ASCEND_AICPU_PATH", "TOOLCHAIN_HOME", "PATH")
    aexp = [f"export {k}={shlex.quote(os.environ[k])}" for k in ascend_keys if os.environ.get(k)]
    port = _free_port(31810)
    extra_args = list(cfg["pangu_args"]) + [
        "--train-iters", "25", "--seed", "42", "--log-interval", "1",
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
        EXP4_WRAPPER,
        "sys.argv=['PanGu.entrypoints.pretrain_omni']+sys.argv[1:]",
        "runpy.run_module('PanGu.entrypoints.pretrain_omni',run_name='__main__')",
    ])
    lt = cfg["local_tmp_root"]
    abort_evt = threading.Event()
    wt = threading.Thread(target=watch_e4, daemon=True)
    wt.start()

    def launch_pg(it):
        nr, ip = it
        lf = log_dir / f"node{nr}.log"
        plog = f"{lt}/plog/exp4_n{nr}"
        pyc = f"{lt}/pyc/exp4_n{nr}"
        lpy = f"{lt}/launch_exp4_n{nr}.py"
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
    stop_w.set()
    wt.join(timeout=5)
    wall_s = round(time.monotonic() - t0, 2)
    time.sleep(2.5)
    segs = _analyze_segs(cap_dir) if all(v == 0 for v in node_rcs.values()) else []
    mp = meta_dir / "exp4_r0.json"
    rm = json.loads(mp.read_text(encoding="utf-8")) if mp.is_file() else None
    post = _idle_and_tmp(worker_ips)
    out = {
        "worker_indices": idxs, "node_rcs": node_rcs, "wall_s": wall_s, "trig_events": trig_evts,
        "exit_trigger_txt": (cap_dir / ".trigger").read_text(encoding="utf-8") if (cap_dir / ".trigger").is_file() else None,
        "wrapper_r0": rm, "segs": segs, "cap_dir": str(cap_dir), "post_idle": post,
    }
    (base_dir / "exp4_summary.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("BE4"); print(json.dumps(out)); print("EE4")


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
        input=REMOTE_EXP4.encode("utf-8"), capture_output=True, timeout=600, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BE4\n" in so and "\nEE4" in so:
        sys.stdout.write(so.split("BE4\n", 1)[1].split("\nEE4", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
