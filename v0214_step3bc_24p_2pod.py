#!/usr/bin/env python3
"""v0.2.14 (e4f9c320) Case 3B (3-node 24P greedy 16+8 + domain Fail-Open & mixed .trigger) + Case 3C (4-node 32P synthetic 2-Pod real L1 rdma_ndr)."""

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

REMOTE_3BC = r'''#!/usr/bin/env python3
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

NPU_LOOP_PY = r"""
import inspect, json, os, time
from pathlib import Path
import torch
import torch.distributed as dist
import torch_npu
import tilexr_straggler.training as _tr
import tilexr_straggler.segments as _sg
import tilexr_straggler.link_check as _lc

mode = os.environ["TXR_CASE_MODE"]
cap_dir = Path(os.environ["TXR_CAP_DIR"])
meta_dir = Path(os.environ["TXR_META_DIR"])
n_steps = int(os.environ["TXR_N_STEPS"])
local_rank = int(os.environ["LOCAL_RANK"])
rank = int(os.environ["RANK"])
world_size = int(os.environ["WORLD_SIZE"])

torch.npu.set_device(local_rank)
dist.init_process_group(backend="hccl")
x = torch.ones(4096, dtype=torch.float32, device=f"npu:{local_rank}")
dist.all_reduce(x)
torch.npu.synchronize()

rec = {
    "rank": rank, "world_size": world_size, "mode": mode,
    "is_two_level": None, "is_host_leader": None, "leader_group_size": None,
    "leader_rounds_deltas": [], "domain_id": None, "domain_size": None, "domain_rank": None,
    "init_prime_count": 0, "init_prime_err": None, "destroy_count": 0, "destroy_ok": None,
    "batch_calls": [], "dyn_events": [], "cal_gens": [], "l1_backends": [],
}

_orig_sg_init = _sg.Segments.__init__
def _wrap_sg_init(self, *args, **kwargs):
    _orig_sg_init(self, *args, **kwargs)
    ctl = getattr(self, "_control", None)
    if ctl is not None:
        rec["is_two_level"] = bool(getattr(ctl, "is_two_level", False))
        rec["is_host_leader"] = bool(getattr(ctl, "is_host_leader", False))
        lg = getattr(ctl, "_leader_group", None)
        if lg is not None:
            rec["leader_group_size"] = int(dist.get_world_size(lg))
_sg.Segments.__init__ = _wrap_sg_init

_orig_sg_close = _sg.Segments.close
def _wrap_sg_close(self, *args, **kwargs):
    seg_no = self.number
    ctl = getattr(self, "_control", None)
    lr0 = getattr(ctl, "leader_rounds", None)
    rv = _orig_sg_close(self, *args, **kwargs)
    lr1 = getattr(ctl, "leader_rounds", None)
    if lr0 is not None and lr1 is not None:
        rec["leader_rounds_deltas"].append({"seg": seg_no, "delta": int(lr1) - int(lr0)})
    cals = self.window._clock_info.get("calibrations") or []
    rec["cal_gens"].append({"seg": seg_no, "n_cal": len(cals), "gen": cals[-1].get("generation") if cals else None})
    for c in cals:
        for dom in (c.get("domains") or []):
            if dom.get("level") == 1:
                rec["l1_backends"].append(str(dom.get("backend")))
    # Write .trigger after seg 0 closes on rank 0 for 3B-2 and 3C
    if rank == 0 and seg_no == 0:
        if mode == "3b2_failopen":
            trig = {"cmd_id": "mix-full7-recal", "actions": ["set_link_check_profile", "recalibrate"], "params": {"set_link_check_profile": {"profile": "full7"}}}
            tmp = cap_dir / ".trigger.tmp"
            tmp.write_text(json.dumps(trig), encoding="utf-8")
            os.replace(str(tmp), str(cap_dir / ".trigger"))
        elif mode == "3c_2pod":
            trig = {"cmd_id": "pod-recal-1", "actions": ["recalibrate"], "params": {}}
            tmp = cap_dir / ".trigger.tmp"
            tmp.write_text(json.dumps(trig), encoding="utf-8")
            os.replace(str(tmp), str(cap_dir / ".trigger"))
    return rv
_sg.Segments.close = _wrap_sg_close

_orig_sg_shutdown = _sg.Segments.shutdown
def _wrap_sg_shutdown(self, *args, **kwargs):
    rv = _orig_sg_shutdown(self, *args, **kwargs)
    rec["dyn_events"] = list(self.window._clock_info.get("dynamic_events") or [])
    return rv
_sg.Segments.shutdown = _wrap_sg_shutdown

_orig_lc_init = _lc.LinkCheckSession.__init__
def _wrap_lc_init(self, domain_plan, *args, **kwargs):
    _orig_lc_init(self, domain_plan, *args, **kwargs)
    rec["domain_id"] = int(domain_plan.domain_id)
    rec["domain_size"] = int(domain_plan.domain_size)
    rec["domain_rank"] = int(domain_plan.domain_rank)
_lc.LinkCheckSession.__init__ = _wrap_lc_init

_orig_lc_prime = _lc.LinkCheckSession.init_and_prime
def _wrap_lc_prime(self, *args, **kwargs):
    rec["init_prime_count"] += 1
    if mode == "3b2_failopen" and int(self.domain_plan.domain_id) == 0:
        rec["init_prime_err"] = "injected_domain0_init_fail"
        raise RuntimeError("injected_domain0_init_fail")
    return _orig_lc_prime(self, *args, **kwargs)
_lc.LinkCheckSession.init_and_prime = _wrap_lc_prime

_orig_lc_run = _lc.LinkCheckSession._run
def _wrap_lc_run(self, window, step, layers, *args, **kwargs):
    rv = _orig_lc_run(self, window, step, layers, *args, **kwargs)
    rec["batch_calls"].append({
        "step": step, "tier": kwargs.get("tier"),
        "seg": Path(kwargs["segment_dir"]).name if kwargs.get("segment_dir") is not None else None,
        "layers": [s.name for s in layers],
        "status_code": rv.get("status_code") if isinstance(rv, dict) else None,
        "batch_wall_ms": round(float(rv["batch_wall_ns"]) / 1e6, 3) if (isinstance(rv, dict) and isinstance(rv.get("batch_wall_ns"), (int, float))) else None,
    })
    return rv
_lc.LinkCheckSession._run = _wrap_lc_run

_orig_lc_close = _lc.LinkCheckSession.close
def _wrap_lc_close(self, *args, **kwargs):
    rec["destroy_count"] += 1
    try:
        rv = _orig_lc_close(self, *args, **kwargs)
        rec["destroy_ok"] = True
        return rv
    except Exception:
        rec["destroy_ok"] = False
        raise
_lc.LinkCheckSession.close = _wrap_lc_close

with _tr.training_session(capture_dir=cap_dir, step_every=1, segment_steps=5, segment_keep=4) as gate:
    for step in range(1, n_steps + 1):
        gate.on_step_begin(step)
        dist.all_reduce(x)
        torch.npu.synchronize()
        time.sleep(0.05)

meta_dir.mkdir(parents=True, exist_ok=True)
tmp = meta_dir / f"rank{rank:05d}.json.tmp"
tmp.write_text(json.dumps(rec), encoding="utf-8")
os.replace(str(tmp), str(meta_dir / f"rank{rank:05d}.json"))
dist.destroy_process_group()
"""


def _run(argv, timeout=180):
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or ""), (p.stderr or "")
    except Exception as exc:
        return -1, "", str(exc)


def _ssh_argv(ip, cmd):
    return [
        "ssh", "-F", "none", "-T", "-i", "/root/.ssh/id_rsa", "-p", "2222",
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "LogLevel=ERROR",
        f"root@{ip}", cmd,
    ]


def _local_eth0_ip():
    return subprocess.run(["ip", "-4", "-o", "addr", "show", "eth0"], capture_output=True, text=True).stdout.split()[3].split("/")[0]


def _probe_hosts(vc_hosts):
    my_host = os.uname().nodename.split(".")[0]
    code = (
        "import json, os, subprocess\n"
        "from pathlib import Path\n"
        "smi=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10).stdout\n"
        "idle=sum(1 for l in smi.splitlines() if 'No running processes found in NPU' in l)\n"
        "e4=subprocess.run(['ip','-4','-o','addr','show','eth0'],capture_output=True,text=True,timeout=5).stdout.split()\n"
        "ip=e4[3].split('/')[0] if len(e4)>=4 else ''\n"
        "me=os.getpid(); left=[]\n"
        "for pid in os.listdir('/proc'):\n"
        "  if not pid.isdigit() or int(pid)==me: continue\n"
        "  try: c=open(f'/proc/{pid}/cmdline','rb').read().replace(b'\\x00',b' ').decode('utf-8','replace')\n"
        "  except OSError: continue\n"
        "  if any(k in c for k in ('pretrain_omni','torchrun','txr_case_')): left.append(int(pid))\n"
        "tmp_res={}\n"
        "for pfx in ('tilexr-probe','tilexr-ctl','tilexr-topo','tilexr-link'):\n"
        "  hits=[p.name for p in Path('/tmp').glob(pfx+'*')]\n"
        "  if hits: tmp_res[pfx]=hits[:6]\n"
        "print('BP'); print(json.dumps({'ip':ip,'idle':idle,'leftover':left,'tmp_residue':tmp_res})); print('EP')\n"
    )
    def one(it):
        idx, h = it
        av = ["python3", "-B", "-"] if (idx == 0 or h.split(".")[0] == my_host) else _ssh_argv(h, "python3 -B -")
        r = subprocess.run(av, input=code, capture_output=True, text=True, timeout=25)
        so = (r.stdout or "").replace("\r", "")
        if "BP\n" in so and "EP" in so:
            return idx, {"ok": True, **json.loads(so.split("BP\n", 1)[1].split("EP", 1)[0].strip())}
        return idx, {"ok": False, "rc": r.returncode}
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(vc_hosts)) as ex:
        return dict(ex.map(one, enumerate(vc_hosts)))


def _run_cli(host_ip, py_bin, cli_args, timeout=180):
    py_dir = str(Path(py_bin).parent)
    cli_bin = f"{py_dir}/tilexr-straggler"
    env = dict(os.environ)
    env["PATH"] = f"{py_dir}:" + env.get("PATH", "")
    env["ASCEND_VISIBLE_DEVICES"] = ""
    env["CUDA_VISIBLE_DEVICES"] = ""
    try:
        p = subprocess.run([cli_bin, *[str(a) for a in cli_args]], env=env, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout or ""), (p.stderr or "")
    except Exception as exc:
        return -1, "", str(exc)


def _pick_free_port(start_port):
    for p in range(start_port, start_port + 80):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("", p))
                return p
            except OSError:
                continue
    raise RuntimeError("no free port")


def _slice_rt(n_nodes, out_path: Path, *, synthetic_2pod: bool):
    rt = json.loads(Path("/user/config/jobstart_hccl.json").read_bytes())
    by_rank = {int(str(d["rank_id"])): d for d in rt.get("rank_list", [])}
    out_rl = []
    rid = 0
    for wi in range(n_nodes):
        for lr in range(8):
            nd = dict(by_rank[wi * 8 + lr])
            nd["rank_id"] = str(rid)
            if synthetic_2pod and wi >= 2:
                new_ll = []
                for lv in (nd.get("level_list") or []):
                    lvc = dict(lv)
                    if int(lvc.get("net_layer", -1)) == 1:
                        lvc["net_instance_id"] = "deadbeef-2222-4444-8888-syntheticpod2"
                    new_ll.append(lvc)
                nd["level_list"] = new_ll
            out_rl.append(nd)
            rid += 1
    rt_sub = dict(rt)
    rt_sub["rank_count"] = str(len(out_rl))
    rt_sub["rank_list"] = out_rl
    out_path.write_text(json.dumps(rt_sub), encoding="utf-8")


def _run_case(mode, n_nodes, n_steps, base_dir: Path, rt_path: Path, worker_ips, my_ip, py_bin, plib, local_tmp, start_port):
    run_dir = base_dir / mode
    if run_dir.exists():
        shutil.rmtree(run_dir)
    log_dir, cap_dir, meta_dir = run_dir / "logs", run_dir / "capture", run_dir / "meta"
    log_dir.mkdir(parents=True, exist_ok=True)
    meta_dir.mkdir(parents=True, exist_ok=True)
    port = _pick_free_port(start_port)
    ascend_keys = ("LD_LIBRARY_PATH", "ASCEND_HOME_PATH", "ASCEND_TOOLKIT_HOME", "ASCEND_OPP_PATH", "ASCEND_CUSTOM_OPP_PATH", "ATB_HOME_PATH", "ASCEND_AICPU_PATH", "TOOLCHAIN_HOME", "PATH")
    ascend_exports = [f"export {k}={shlex.quote(os.environ[k])}" for k in ascend_keys if os.environ.get(k)]
    abort_evt = threading.Event()
    t0 = time.monotonic()

    def launch(it):
        nr, ip = it
        lf = log_dir / f"node{nr}.log"
        plog = f"{local_tmp}/plog/{mode}/n{nr}"
        pyc = f"{local_tmp}/pycache/{mode}/n{nr}"
        lpy = f"{local_tmp}/txr_case_{mode}_n{nr}.py"
        lines = [
            "set -uo pipefail",
            f"mkdir -p {plog!r} {pyc!r} {str(log_dir)!r} {str(meta_dir)!r}",
            "source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1 || source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || true",
            *ascend_exports,
            "for _v in $(env | awk -F= '/^(IBV_|RDMAV_|TILEXR_|PANGU_TILEXR_)/{print $1}'); do unset \"$_v\" || true; done",
            "unset LD_PRELOAD || true",
            f"export PYTHONPYCACHEPREFIX={pyc!r}",
            f"export ASCEND_PROCESS_LOG_PATH={plog!r}",
            f"export RANK_TABLE_FILE={str(rt_path)!r}",
            "export HCCL_WHITELIST_DISABLE=1",
            "export GLOO_SOCKET_IFNAME=eth0",
            "export HCCL_SOCKET_IFNAME=eth0",
            "export PYTHONUNBUFFERED=1",
            f"cat <<'EOF_TXR_BC' > {lpy!r}",
            NPU_LOOP_PY,
            "EOF_TXR_BC",
            f"export LD_PRELOAD={plib!r}",
            f"export TXR_CASE_MODE={mode}",
            f"export TXR_CAP_DIR={shlex.quote(str(cap_dir))}",
            f"export TXR_META_DIR={shlex.quote(str(meta_dir))}",
            f"export TXR_N_STEPS={n_steps}",
            f"{shlex.quote(str(Path(py_bin).parent / 'torchrun'))} --nnodes={n_nodes} --nproc_per_node=8 --node_rank={nr} --master_addr={worker_ips[0]} --master_port={port} {shlex.quote(lpy)} >{shlex.quote(str(lf))} 2>&1",
            "exit $?",
        ]
        av = ["bash", "-s"] if ip == my_ip else _ssh_argv(ip, "bash -s")
        p = subprocess.Popen(av, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
        p.stdin.write("\n".join(lines) + "\n")
        p.stdin.close()
        deadline = time.monotonic() + 240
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
        if rc == 0:
            rc = p.returncode
        if rc != 0:
            abort_evt.set()
        return str(nr), rc

    with concurrent.futures.ThreadPoolExecutor(max_workers=n_nodes) as ex:
        node_rcs = dict(ex.map(launch, list(enumerate(worker_ips))))
    wall_s = round(time.monotonic() - t0, 2)
    all_ok = all(v == 0 for v in node_rcs.values())

    rdma_hits = []
    for nr in range(n_nodes):
        lp = log_dir / f"node{nr}.log"
        if lp.is_file():
            for ln in lp.read_text(encoding="utf-8", errors="replace").splitlines():
                if any(k in ln for k in ("Auto-discovered RDMA NIC", "RDMA selected", "domain_id=", "Fail-Open")):
                    rdma_hits.append(f"[n{nr}] " + ln.strip()[:160])

    recs = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(meta_dir.glob("rank*.json"))] if meta_dir.is_dir() else []
    by_dom = {}
    leaders = [r for r in recs if r.get("is_host_leader")]
    for r in recs:
        did = r.get("domain_id")
        by_dom.setdefault(str(did), {"n_ranks": 0, "sizes": set(), "prime_cnt": 0, "prime_errs": 0, "destroy_ok": 0, "calls": 0, "layers_seen": set()})
        d = by_dom[str(did)]
        d["n_ranks"] += 1
        d["sizes"].add(r.get("domain_size"))
        d["prime_cnt"] += int(r.get("init_prime_count") or 0)
        if r.get("init_prime_err"):
            d["prime_errs"] += 1
        if r.get("destroy_ok") is True:
            d["destroy_ok"] += 1
        d["calls"] += len(r.get("batch_calls") or [])
        for bc in r.get("batch_calls") or []:
            d["layers_seen"].update(bc.get("layers") or [])
    dom_sum = {k: {"n_ranks": v["n_ranks"], "sizes": sorted(v["sizes"]), "prime_cnt": v["prime_cnt"], "prime_errs": v["prime_errs"], "destroy_ok": v["destroy_ok"], "calls": v["calls"], "layers_seen": sorted(v["layers_seen"])} for k, v in sorted(by_dom.items())}
    r0 = recs[0] if recs else {}
    l1_bks = sorted({b for r in recs for b in (r.get("l1_backends") or [])})
    lr_deltas = {}
    for l in leaders:
        for d in l.get("leader_rounds_deltas") or []:
            lr_deltas.setdefault(str(d["seg"]), set()).add(int(d["delta"]))

    # Analyze seg 0, seg 1 (bucketed)
    segs_out = []
    sroot = cap_dir / "segments"
    if all_ok and sroot.is_dir():
        time.sleep(1.5)
        sdirs = sorted(sd for ident in sroot.iterdir() if ident.is_dir() for sd in ident.iterdir() if sd.is_dir() and (sd / "segment.json").is_file())
        for sd in sdirs:
            sj = json.loads((sd / "segment.json").read_text(encoding="utf-8"))
            lsums = sorted(str(p.relative_to(sd)) for p in sd.glob("b*/host_*.link_summary.json"))
            owd_neg = 0
            for rel in lsums:
                lo = json.loads((sd / rel).read_text(encoding="utf-8"))
                for rep in lo.get("ranks") or []:
                    for _, ld in (rep.get("layers") or {}).items():
                        for _, ov in (ld.get("peer_owd_ns") or {}).items():
                            if float(ov) < 0:
                                owd_neg += 1
            al = None
            sm = None
            if lsums:
                rc_l, out_l, err_l = _run_cli(my_ip, py_bin, ["analyze-link", str(sd)], timeout=90)
                if rc_l == 0:
                    lo = json.loads(out_l)
                    al = {
                        "rc": 0, "status": lo.get("status"), "healthy": lo.get("healthy"),
                        "domains": [{"id": d.get("domain_id"), "n_present": len(d.get("present_ranks") or []), "complete": d.get("complete"), "healthy": (d.get("analysis") or {}).get("healthy"), "fault": (d.get("analysis") or {}).get("fault_class")} for d in (lo.get("domains") or [])],
                    }
                else:
                    al = {"rc": rc_l, "err": err_l[-120:]}
                rc_s, out_s, _ = _run_cli(my_ip, py_bin, ["summarize-segment", str(sd)], timeout=60)
                if rc_s == 0:
                    so = json.loads(out_s)
                    sm = {"rc": 0, "n_node_summaries": so.get("n_node_summaries"), "n_link_domains": len(((so.get("link_check") or {}).get("domains") or [])), "link_healthy": (so.get("link_check") or {}).get("healthy")}
            segs_out.append({"seg": sd.name, "steps": sj.get("steps"), "bucket_count": sj.get("bucket_count"), "lsums": lsums, "owd_neg": owd_neg, "analyze_link": al, "summarize": sm})

    err_tail = []
    if not all_ok:
        for nr in range(n_nodes):
            fp = log_dir / f"node{nr}.log"
            if not fp.is_file(): continue
            hits = [l.strip()[:160] for l in fp.read_text(encoding="utf-8", errors="replace").splitlines() if any(k in l for k in ("Traceback", "RuntimeError:", "ValueError:", "Error:"))][-3:]
            if hits: err_tail.append(f"[n{nr}] " + " | ".join(hits))

    return {
        "mode": mode, "all_ok": all_ok, "wall_s": wall_s, "node_rcs": node_rcs,
        "n_ranks_meta": len(recs), "is_two_level_all": all(r.get("is_two_level") is True for r in recs),
        "leader_group_sizes": sorted({r.get("leader_group_size") for r in leaders}),
        "leader_rounds_per_seg": {k: sorted(v) for k, v in sorted(lr_deltas.items())},
        "domains": dom_sum, "l1_backends": l1_bks,
        "cal_gens_r0": r0.get("cal_gens"),
        "dyn_events_r0": r0.get("dyn_events"),
        "dyn_events_dom1": next((r.get("dyn_events") for r in recs if r.get("domain_id") == 1), None),
        "rdma_log_hits": rdma_hits[:10],
        "segs": segs_out, "err_tail": err_tail,
    }


def main():
    rcfg = json.loads(sys.argv[1])
    vc = [h.strip() for h in os.environ.get("VC_WORKER_HOSTS", "").split(",") if h.strip()]
    pre = _probe_hosts(vc)
    if len(vc) < 4 or not all(pre[i].get("ok") and pre[i].get("idle") == 8 and not pre[i].get("leftover") for i in range(4)):
        print("B3BC"); print(json.dumps({"aborted": "not_idle_4"})); print("E3BC"); return

    my_ip = _local_eth0_ip()
    ips4 = [pre[i]["ip"] for i in range(4)]
    py_bin = rcfg["python_bin"]
    plib = subprocess.run([py_bin, "-B", "-c", "from tilexr_straggler._libs import probe_lib_path; print(probe_lib_path())"], capture_output=True, text=True, check=True).stdout.strip()
    base_dir = Path(rcfg["run_root"])
    base_dir.mkdir(parents=True, exist_ok=True)
    local_tmp = rcfg["local_tmp_root"]

    rt_24 = base_dir / "rt_24p.json"
    _slice_rt(3, rt_24, synthetic_2pod=False)
    rt_2pod = base_dir / "rt_32p_2pod.json"
    _slice_rt(4, rt_2pod, synthetic_2pod=True)

    res_3b1 = _run_case("3b1_24p_ok", 3, 16, base_dir, rt_24, ips4[:3], my_ip, py_bin, plib, local_tmp, 31940)
    res_3b2 = _run_case("3b2_failopen", 3, 16, base_dir, rt_24, ips4[:3], my_ip, py_bin, plib, local_tmp, 31960)
    res_3c = _run_case("3c_2pod", 4, 16, base_dir, rt_2pod, ips4, my_ip, py_bin, plib, local_tmp, 31980)

    post = _probe_hosts(vc)
    out = {
        "case_3b1": res_3b1, "case_3b2": res_3b2, "case_3c": res_3c,
        "post_ok_all": all(v.get("ok") and v.get("idle") == 8 and not v.get("leftover") and not v.get("tmp_residue") for v in post.values()),
        "post_map": {str(k): {"idle": v.get("idle"), "left": len(v.get("leftover") or []), "tmp": v.get("tmp_residue")} for k, v in sorted(post.items())},
        "run_root": str(base_dir),
    }
    (base_dir / "case3bc_summary.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    print("B3BC"); print(json.dumps(out)); print("E3BC")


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
        input=REMOTE_3BC.encode("utf-8"), capture_output=True, timeout=840, creationflags=NO_WIN,
    )
    so = r.stdout.decode("utf-8", "replace").replace("\r", "")
    if "B3BC\n" in so and "\nE3BC" in so:
        sys.stdout.write(so.split("B3BC\n", 1)[1].split("\nE3BC", 1)[0].strip() + "\n")
    else:
        sys.stdout.write(json.dumps({"aborted": "parse_fail", "rc": r.returncode, "err": _clean(r.stderr.decode("utf-8", "replace"), 300), "tail": _clean(so[-300:], 300)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
