#!/usr/bin/env python3
"""Step 3b for v0.2.10 IBVERBS=1 (2203d6a4): Case N3 (A1 -> C_v0210_default -> A2, 60 iters, step_every=10) + N1 loss cmp + final idle cleanup check."""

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

REMOTE_N3 = r'''#!/usr/bin/env python3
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
import struct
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


def _ssh_argv(ip, cmd):
    return [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR",
        f"root@{ip}", cmd,
    ]


def _local_eth0_ip():
    return subprocess.run(["ip", "-4", "-o", "addr", "show", "eth0"], capture_output=True, text=True).stdout.split()[3].split("/")[0]


def _worker_idle(worker_ips):
    my_ip = _local_eth0_ip()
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
        av = ["python3", "-B", "-"] if ip == my_ip else _ssh_argv(ip, "python3 -B -")
        r = subprocess.run(av, input=code, capture_output=True, text=True, timeout=25)
        so = (r.stdout or "").replace("\r", "")
        if "BC\n" in so and "EC" in so:
            return str(idx), {"ok": True, **json.loads(so.split("BC\n", 1)[1].split("EC", 1)[0].strip())}
        return str(idx), {"ok": False, "rc": r.returncode}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(worker_ips)) as ex:
        return dict(ex.map(one, list(enumerate(worker_ips))))


def _install_verify(worker_ips, py_bin, whl_path: str):
    my_ip = _local_eth0_ip()
    code = (
        "import json, subprocess, sys\n"
        f"r=subprocess.run([{py_bin!r},'-m','pip','install','--no-deps','--force-reinstall',{whl_path!r}],capture_output=True,text=True,timeout=120)\n"
        "if r.returncode!=0: print('BI'); print(json.dumps({'ok':False,'err':(r.stderr or '')[-180:]})); print('EI'); sys.exit(0)\n"
        f"c=subprocess.run([{py_bin!r},'-B','-c','import json,importlib.metadata as md,tilexr_straggler; from tilexr_straggler._libs import probe_lib_path; from pathlib import Path; p=Path(tilexr_straggler.__file__).parent/\"lib/libtile-comm.so\"; print(json.dumps({{\"ver\":md.version(\"tilexr-straggler\"),\"lc_size\":p.stat().st_size,\"plib\":str(probe_lib_path())}}))'],capture_output=True,text=True,timeout=20)\n"
        "d=json.loads(c.stdout.strip().splitlines()[-1]) if c.returncode==0 else {'err':c.stderr[-140:]}\n"
        "print('BI'); print(json.dumps({'ok':(c.returncode==0),'host':__import__('os').uname().nodename.split('.')[0],**d})); print('EI')\n"
    )
    def one(it):
        idx, ip = it
        av = [py_bin, "-B", "-"] if ip == my_ip else _ssh_argv(ip, f"{py_bin} -B -")
        r = subprocess.run(av, input=code, capture_output=True, text=True, timeout=150)
        so = (r.stdout or "").replace("\r", "")
        if "BI\n" in so and "EI" in so:
            return str(idx), json.loads(so.split("BI\n", 1)[1].split("EI", 1)[0].strip())
        return str(idx), {"ok": False, "rc": r.returncode}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(worker_ips)) as ex:
        return dict(ex.map(one, list(enumerate(worker_ips))))


def _pick_free_port(start_port):
    for p in range(start_port, start_port + 80):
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
    rl = sorted([d for d in rt.get("rank_list", []) if int(str(d["rank_id"])) in wanted], key=lambda x: int(str(x["rank_id"])))
    out_path.write_text(json.dumps({"version": rt.get("version", "2.0"), "status": rt.get("status", "completed"), "rank_list": [dict(d, rank_id=str(ni)) for ni, d in enumerate(rl)]}), encoding="utf-8")


def _parse_losses(log_dir: Path):
    for name in ("node3.log", "node2.log", "node1.log", "node0.log"):
        lp = log_dir / name
        if not lp.is_file():
            continue
        losses, times = {}, []
        for ln in lp.read_text(encoding="utf-8", errors="replace").splitlines():
            mi = ITER_RE.search(ln)
            if not mi:
                continue
            it = int(mi.group(1))
            ml = re.search(r"lm loss\s*:\s*([0-9.eE+-]+)", ln) or re.search(r"\bloss\s*:\s*([0-9.eE+-]+)", ln)
            if ml:
                losses[it] = ml.group(1)
            mt = re.search(r"elapsed time per iteration \(ms\)\s*:\s*([0-9.eE+-]+)", ln)
            if mt:
                times.append((it, float(mt.group(1))))
        if losses:
            return name, losses, times
    return "", {}, []


def _stats(vals):
    if not vals:
        return None
    return {
        "n": len(vals),
        "mean": round(statistics.mean(vals), 3),
        "median": round(statistics.median(vals), 3),
        "min": round(min(vals), 3),
        "max": round(max(vals), 3),
        "stdev": round(statistics.stdev(vals), 3) if len(vals) > 1 else 0.0,
    }


def _root_scatter_check(cap_dir: Path):
    if not cap_dir.is_dir():
        return {"cap_exists": False, "root_batch0_count": 0, "root_rank_clock_count": 0}
    b0 = sorted(p.name for p in cap_dir.glob("batch0-rank*.json"))
    rc = sorted(str(p.relative_to(cap_dir)) for p in cap_dir.glob("rank*/clock.json"))
    return {"cap_exists": True, "root_batch0_count": len(b0), "root_rank_clock_count": len(rc)}


def _run_round(cfg, tag, enable_tilexr, iters, step_every, port, base_dir: Path, rt_path: Path, worker_ips, plib):
    psrc = cfg["pangu_source"]
    run_dir = base_dir / tag
    log_dir = run_dir / "logs"
    cap_dir = run_dir / "capture"
    if run_dir.exists():
        shutil.rmtree(run_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    extra_args = list(cfg["pangu_args"]) + [
        "--train-iters", str(iters), "--seed", "42", "--log-interval", "1",
    ]
    if enable_tilexr:
        extra_args += [
            "--enable-tilexr", "--tilexr-capture-dir", str(cap_dir),
            "--tilexr-probe-step-every", str(step_every),
        ]
    ascend_keys = ("LD_LIBRARY_PATH", "ASCEND_HOME_PATH", "ASCEND_TOOLKIT_HOME", "ASCEND_OPP_PATH", "ASCEND_CUSTOM_OPP_PATH", "ATB_HOME_PATH", "ASCEND_AICPU_PATH", "TOOLCHAIN_HOME", "PATH")
    ascend_exports = [f"export {k}={shlex.quote(os.environ[k])}" for k in ascend_keys if os.environ.get(k)]
    base_py = os.environ.get("PYTHONPATH", "")
    full_py = f"{psrc}:{base_py}" if base_py else psrc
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
        "sys.argv=['PanGu.entrypoints.pretrain_omni']+sys.argv[1:]",
        "runpy.run_module('PanGu.entrypoints.pretrain_omni',run_name='__main__')",
    ])
    abort_evt = threading.Event()
    t0 = time.monotonic()

    my_ip = _local_eth0_ip()

    def launch(it):
        nr, ip = it
        lf = log_dir / f"node{nr}.log"
        lt = cfg["local_tmp_root"]
        plog = f"{lt}/plog/{base_dir.name}_{tag}/n{nr}"
        pyc = f"{lt}/pycache/{base_dir.name}_{tag}/n{nr}"
        lpy = f"{lt}/launch_omni_{base_dir.name}_{tag}_n{nr}.py"
        lines = [
            "set -uo pipefail",
            f"mkdir -p {plog!r} {pyc!r} {str(log_dir)!r}",
            "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || true",
            *ascend_exports, f"cd {psrc!r}",
            *[f"unset {k} || true" for k in ENV_UNSET],
            f"export PYTHONPATH={full_py!r}:\"${{PYTHONPATH:-}}\"",
            f"export PYTHONPYCACHEPREFIX={pyc!r}",
            f"export ASCEND_PROCESS_LOG_PATH={plog!r}",
            f"export RANK_TABLE_FILE={str(rt_path)!r}",
            "export HCCL_DETERMINISTIC=true", "export TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1",
            "export HCCL_WHITELIST_DISABLE=1", "export GLOO_SOCKET_IFNAME=eth0",
            "export HCCL_SOCKET_IFNAME=eth0", "export CUDA_DEVICE_MAX_CONNECTIONS=1",
            f"cat <<'EOF_TXR_L' > {lpy!r}",
            lpy_body,
            "EOF_TXR_L",
            f"export LD_PRELOAD={plib!r}" if enable_tilexr else "unset LD_PRELOAD || true",
            "env | grep -E '^(LD_PRELOAD|TILEXR_|IBV_|RDMAV_)' | sort > " + shlex.quote(str(log_dir / f"env{nr}.txt")) + " || true",
            f"torchrun --nnodes={len(worker_ips)} --nproc_per_node=8 --node_rank={nr} --master_addr={worker_ips[0]} --master_port={port} {shlex.quote(lpy)} " + " ".join(shlex.quote(str(x)) for x in extra_args) + f" >{shlex.quote(str(lf))} 2>&1",
            "exit $?",
        ]
        av = ["bash", "-s"] if ip == my_ip else _ssh_argv(ip, "bash -s")
        p = subprocess.Popen(av, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        p.stdin.write("\n".join(lines) + "\n")
        p.stdin.close()
        deadline = time.monotonic() + 420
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
                break
            time.sleep(0.5)
        if rc == 0:
            rc = p.returncode
        if rc != 0:
            abort_evt.set()
        return str(nr), rc

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
        node_rcs = dict(ex.map(launch, list(enumerate(worker_ips))))
    wall_s = round(time.monotonic() - t0, 2)
    all_ok = all(v == 0 for v in node_rcs.values())
    loss_node, losses, times = _parse_losses(log_dir)
    all_ms = [ms for _, ms in times]
    steady_ms = [ms for it, ms in times if it > 5]
    seg_info = []
    if enable_tilexr and all_ok:
        time.sleep(1.5)
        sroot = cap_dir / "segments"
        if sroot.is_dir():
            for ident in sorted(sroot.iterdir()):
                if not ident.is_dir():
                    continue
                for sd in sorted(ident.iterdir()):
                    if sd.is_dir() and (sd / "segment.json").is_file():
                        sj = json.loads((sd / "segment.json").read_text(encoding="utf-8"))
                        tars = sorted(sd.glob("host_*.tar"))
                        sums = sorted(sd.glob("host_*.node_summary.json"))
                        bin_b, clk_b, tar_b, sum_b, dropped, sampled_out, pause_ms = 0, 0, sum(p.stat().st_size for p in tars), sum(p.stat().st_size for p in sums), 0, 0, []
                        for tp in tars:
                            with tarfile.open(tp, "r:") as tf:
                                for m in tf.getmembers():
                                    if not m.isfile():
                                        continue
                                    raw = tf.extractfile(m).read()
                                    if m.name.endswith(".bin"):
                                        bin_b += len(raw)
                                        if len(raw) >= 64 and raw[-17] == 0x84:
                                            dr, so = struct.unpack_from("<QQ", raw, len(raw) - 16)
                                            dropped += dr
                                            sampled_out += so
                                    elif m.name.endswith("clock.json"):
                                        clk_b += len(raw)
                                        cj = json.loads(raw.decode("utf-8"))
                                        ls = cj.get("last_segment")
                                        if isinstance(ls, dict) and ls.get("pause_ms") is not None:
                                            pause_ms.append(float(ls["pause_ms"]))
                        seg_info.append({
                            "seg": sd.name, "steps": sj.get("steps"), "layout": sj.get("layout"),
                            "n_tars": len(tars), "n_sums": len(sums),
                            "bin_bytes": bin_b, "clk_bytes": clk_b, "tar_bytes": tar_b, "sum_bytes": sum_b,
                            "dropped": dropped, "sampled_out": sampled_out,
                            "pause_ms": _stats(pause_ms),
                        })
    scatter = _root_scatter_check(cap_dir) if enable_tilexr else None
    return {
        "tag": tag, "enable_tilexr": enable_tilexr, "iters": iters, "step_every": step_every,
        "all_ok": all_ok, "wall_s": wall_s, "node_rcs": node_rcs, "port": port,
        "env0": (log_dir / "env0.txt").read_text().splitlines() if (log_dir / "env0.txt").is_file() else [],
        "loss_node": loss_node, "loss_count": len(losses), "losses": losses,
        "times_all": _stats(all_ms), "times_steady_gt5": _stats(steady_ms),
        "slow_its_ge600": [[it, round(ms, 1)] for it, ms in times if ms >= 600.0],
        "root_scatter": scatter, "segs": seg_info,
    }


def main():
    rcfg = json.loads(sys.argv[1])
    whl_path = rcfg["whl_path"]
    assert hashlib.sha256(Path(whl_path).read_bytes()).hexdigest() == rcfg["expected_sha"]
    ws = Path(rcfg["ws_root"])
    cfg = json.loads((ws / "runs/pangu32p-big24l-r2/cfg.json").read_text(encoding="utf-8"))
    cfg["local_tmp_root"] = rcfg["local_tmp_root"]
    base_dir = Path(rcfg["run_root"])
    base_dir.mkdir(parents=True, exist_ok=True)
    idxs = rcfg["worker_indices"]
    vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
    worker_ips = [
        subprocess.run(["ip", "-4", "-o", "addr", "show", "eth0"], capture_output=True, text=True).stdout.split()[3].split("/")[0] if i == 0
        else subprocess.run(_ssh_argv(vc[i], "ip -4 -o addr show eth0"), capture_output=True, text=True, timeout=15).stdout.split()[3].split("/")[0]
        for i in idxs
    ]
    pre = _worker_idle(worker_ips)
    if not all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") for v in pre.values()):
        print("BN3"); print(json.dumps({"aborted": "not_idle", "pre": pre})); print("EN3"); return
    w_inst = _install_verify(worker_ips, rcfg["python_bin"], whl_path)
    exp_lc = rcfg.get("expected_lc_size")
    ok_lc = lambda s: (s == exp_lc) if exp_lc else (isinstance(s, int) and s > 1650000)
    if not all(v.get("ok") and v.get("ver") == "0.2.10" and ok_lc(v.get("lc_size")) for v in w_inst.values()):
        print("BN3"); print(json.dumps({"aborted": "install_verify_fail", "w_inst": w_inst, "expected_lc_size": exp_lc})); print("EN3"); return
    rt_sub = base_dir / "jobstart_hccl_sub.json"
    _slice_rt(idxs, rt_sub)
    plib = str(w_inst["0"].get("plib") or "").strip()
    if not plib or not plib.endswith("libtilexr_hccl_probe.so"):
        print("BN3"); print(json.dumps({"aborted": "probe_lib_missing", "plib": plib, "w_inst": w_inst})); print("EN3"); return

    a1 = _run_round(cfg, "A1_base", False, 60, 10, _pick_free_port(31120), base_dir, rt_sub, worker_ips, plib)
    c1 = _run_round(cfg, "C_v0210_default", True, 60, 10, _pick_free_port(31150), base_dir, rt_sub, worker_ips, plib)
    a2 = _run_round(cfg, "A2_base", False, 60, 10, _pick_free_port(31180), base_dir, rt_sub, worker_ips, plib)

    def cmp_loss(b, t):
        common = sorted(set(b) & set(t))
        return {"compared": len(common), "mismatch": len([k for k in common if b[k] != t[k]])}
    loss_cmp = {"C_vs_A1": cmp_loss(a1["losses"], c1["losses"]), "A2_vs_A1": cmp_loss(a1["losses"], a2["losses"])}
    n1_lp = base_dir / "n1_losses.json"
    if n1_lp.is_file():
        n1_l = {int(k): v for k, v in json.loads(n1_lp.read_text(encoding="utf-8")).get("losses", {}).items()}
        loss_cmp["N1_vs_A1"] = cmp_loss(a1["losses"], n1_l)
    for r in (a1, c1, a2):
        r.pop("losses", None)

    overhead = None
    if a1["times_steady_gt5"] and c1["times_steady_gt5"] and a2["times_steady_gt5"]:
        base_med = (a1["times_steady_gt5"]["median"] + a2["times_steady_gt5"]["median"]) / 2.0
        base_mean = (a1["times_steady_gt5"]["mean"] + a2["times_steady_gt5"]["mean"]) / 2.0
        overhead = {
            "base_med_ms": round(base_med, 3),
            "base_mean_ms": round(base_mean, 3),
            "c_med_ms": c1["times_steady_gt5"]["median"],
            "c_mean_ms": c1["times_steady_gt5"]["mean"],
            "med_pct": round((c1["times_steady_gt5"]["median"] - base_med) / base_med * 100.0, 3),
            "mean_pct": round((c1["times_steady_gt5"]["mean"] - base_mean) / base_mean * 100.0, 3),
            "drift_a2_vs_a1_med_pct": round((a2["times_steady_gt5"]["median"] - a1["times_steady_gt5"]["median"]) / a1["times_steady_gt5"]["median"] * 100.0, 3),
        }

    post = _worker_idle(worker_ips)
    out = {"w_inst": w_inst, "rounds": [a1, c1, a2], "loss_cmp": loss_cmp, "overhead": overhead, "post_idle": post}
    (base_dir / "n3_summary.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("BN3"); print(json.dumps(out)); print("EN3")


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
    r = subprocess.run(
        [ssh_bin, *opts, f"root@{args['entry_host']}", f"export PATH={py_dir}:$PATH; {py_bin} -B - {shlex.quote(json.dumps(args['remote_cfg']))}"],
        input=REMOTE_N3.encode("utf-8"), capture_output=True, timeout=960, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "BN3\n" in so and "EN3" in so:
        sys.stdout.write(so.split("BN3\n", 1)[1].split("EN3", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
