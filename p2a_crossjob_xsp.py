#!/usr/bin/env python3
"""Generic cross-job 2-superpod (SP-A job + SP-B job) runner for Gloo rdma_ndr smoke and PanGu Phase 2A."""

from __future__ import annotations

import argparse
import base64
import concurrent.futures
import json
from pathlib import Path
import re
import shlex
import shutil
import statistics
import subprocess
import sys
import threading
import time
import warnings

warnings.simplefilter("ignore")

CTRL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]")
NO_WIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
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

GLOO_CHILD_PY = r"""import os, sys, time
import torch, torch.distributed as dist, torch_npu
from tilexr_straggler import training_session

cap_dir = sys.argv[1]
lr = int(os.environ["LOCAL_RANK"])
torch_npu.npu.set_device(lr)
dist.init_process_group(backend="gloo")
with training_session(capture_dir=cap_dir, step_every=1) as gate:
    for s in range(1, 6):
        gate.on_step_begin(s)
        time.sleep(0.05)
dist.destroy_process_group()
"""

INSPECT_PY = r'''import json, os, re, statistics, subprocess, sys
from pathlib import Path

cfg = json.loads(sys.argv[1])
mode = cfg["mode"]
cap_dir = Path(cfg["cap_dir"])
world_size = int(cfg["world_size"])
half = world_size // 2
step_every = int(cfg.get("step_every", 1))
train_iters = int(cfg.get("train_iters", 5))
run_perfetto = bool(cfg.get("run_perfetto", False))
is_gloo = (mode == "gloo")

def _mm(arr):
    if not arr: return None
    return {"n": len(arr), "min": round(min(arr), 3), "median": round(statistics.median(arr), 3), "max": round(max(arr), 3)}

out = {"world_size": world_size}

# Clock.json aggregation (common to gloo & pangu)
l0_be, l1_be, l1_tr = set(), set(), set()
err_spa, err_spb, err_all, pause_all, repub_ms = [], [], [], [], []
cal_lens, gens_all, idents, dyn_counts = set(), set(), set(), set()
clk_count = clk_top_match = clk_b0_match = clk_has_dyn = 0
r0_dyn_events = r0_timings = r0_domains = spb_domains = None
r0_cal_slim = None
for r in range(world_size):
    rdir = cap_dir / f"rank{r}"
    cj = rdir / "clock.json"
    if not cj.is_file():
        continue
    clk_count += 1
    d = json.loads(cj.read_text(encoding="utf-8"))
    en = d.get("error_ns")
    if isinstance(en, (int, float)):
        err_all.append(en)
        (err_spa if r < half else err_spb).append(en)
    for dm in d.get("domains", []):
        if dm.get("level") == 0:
            l0_be.add(dm.get("backend"))
        elif dm.get("level") == 1:
            l1_be.add(dm.get("backend"))
            l1_tr.add(dm.get("transport"))
    cals = d.get("calibrations")
    if isinstance(cals, list):
        cal_lens.add(len(cals))
        gens_all.add(tuple(c.get("generation") for c in cals))
        if cals and d.get("generation") == cals[-1].get("generation"):
            clk_top_match += 1
    else:
        cal_lens.add(-1)
        gens_all.add((d.get("generation"),))
    idents.add(d.get("identity"))
    b0 = cap_dir / f"batch0-rank{r}.json"
    if not b0.is_file():
        b0 = rdir / f"batch0-rank{r}.json"
    if b0.is_file():
        bo = json.loads(b0.read_text(encoding="utf-8"))
        bg = bo.get("generation") if isinstance(bo, dict) else None
        if bg is None and isinstance(bo, dict) and isinstance(bo.get("clock"), dict):
            bg = bo["clock"].get("generation")
        if bg == d.get("generation"):
            clk_b0_match += 1
    if "dynamic_events" in d:
        clk_has_dyn += 1
        devs = d.get("dynamic_events") or []
        dyn_counts.add(len(devs))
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
        r0_cal_slim = [{k: c.get(k) for k in ("generation", "step", "error_ns", "offset_cycles") if k in c} for c in (cals or [])]
    if r == half:
        spb_domains = [{k: dm.get(k) for k in ("level", "leader", "transport", "backend", "error_cycles", "create_ns", "measure_ns", "destroy_ns")} for dm in d.get("domains", [])]

out.update({
    "clock_count": clk_count,
    "l0_backends": sorted(str(x) for x in l0_be),
    "l1_backends": sorted(str(x) for x in l1_be),
    "l1_transports": sorted(str(x) for x in l1_tr),
    "error_ns_spa": _mm(err_spa),
    "error_ns_spb": _mm(err_spb),
    "error_ns_all": _mm(err_all),
    "clock_cal_lens": sorted(cal_lens),
    "clock_gens_uniform": len(gens_all) == 1,
    "clock_identity_uniform": len(idents) == 1,
    "clock_top_match_latest": clk_top_match,
    "clock_batch0_match": clk_b0_match,
    "clock_has_dyn_events_ranks": clk_has_dyn,
    "clock_dyn_events_counts": sorted(dyn_counts),
    "pause_ms_all": _mm(pause_all),
    "republish_ms_all": _mm(repub_ms),
    "r0_timings_ns": r0_timings,
    "r0_domains": r0_domains,
    "spb_rank0_domains": spb_domains,
    "r0_calibrations": r0_cal_slim,
    "r0_dynamic_events": r0_dyn_events,
})

if not is_gloo:
    from tilexr_straggler import hccl_probe_compact as hpc
    bin_re = re.compile(r"^hccl_probe\.global\.\d+\.1\.bin$")
    single_bin = bin_name_ok = compact_ok = total_bytes = total_ops = f86_reset_ok = 0
    closed_all = True
    dropped_total = sampled_out_total = 0
    shifts, compact_errs = set(), []
    f85_counts, f86_counts, f85_gens_all = set(), set(), set()
    r0_f85_gens, r0_reset_pairs = None, []
    for r in range(world_size):
        rdir = cap_dir / f"rank{r}"
        bins = sorted(rdir.glob("hccl_probe.*.bin")) if rdir.is_dir() else []
        if len(bins) != 1:
            continue
        single_bin += 1
        bp = bins[0]
        if bin_re.match(bp.name):
            bin_name_ok += 1
        total_bytes += bp.stat().st_size
        try:
            _rk, _sz, recs, st = hpc.read_compact(bp)
            compact_ok += 1
            shifts.add(st.get("time_shift"))
            if not st.get("closed"): closed_all = False
            dropped_total += int(st.get("dropped") or 0)
            sampled_out_total += int(st.get("sampled_out") or 0)
            total_ops += len(recs)
        except Exception as exc:
            compact_errs.append(f"r{r}:{str(exc)[:100]}")
            closed_all = False
        # Raw 0x85 / 0x86 frame scan
        data = bp.read_bytes()
        _m, ver, hsz, *_rest = hpc._HEADER.unpack_from(data)
        if ver == 3 and hsz == 64:
            v3 = hpc._V3(data[56])
            cur, sigs, clk = hsz, {}, None
            f85, f86 = [], []
            try:
                while cur < len(data):
                    kind = data[cur]; cur += 1
                    if kind == 0x85 and v3.anchor is not None: v3.need_sync = True
                    if kind < 0x80 or kind == 0x83:
                        _, cur = v3.record(kind, data, cur, clk, sigs); continue
                    if kind in (0x82, 0x86):
                        _bg, c2 = hpc._take(data, cur, hpc._U64)
                        age, c2 = hpc._take(data, c2, hpc._U64)
                        cur = v3.sync(kind, data, cur)
                        if kind == 0x86: f86.append(age)
                        continue
                    if kind == 0x81:
                        ident, cur = hpc._varint(data, cur)
                        comm, cur = hpc._string(data, cur)
                        op, cur = hpc._string(data, cur)
                        row, cur = hpc._fields(data, cur, hpc._CALL_FIELDS)
                        row.update(kind="op", comm=comm, op=op)
                        v3.lanes[ident] = hpc._lane(row); sigs[ident] = row; continue
                    if kind == 0x85:
                        clk, cur = hpc._fields(data, cur, hpc._CLOCK_FIELDS)
                        cur = hpc._drift(data, cur, clk)
                        f85.append(clk.get("generation")); continue
                    if kind == 0x84: break
                    break
            except Exception:
                pass
            f85_counts.add(len(f85)); f86_counts.add(len(f86))
            f85_gens_all.add(tuple(f85))
            drops = [(f86[i-1], f86[i]) for i in range(1, len(f86)) if f86[i] < f86[i-1]]
            if any(a == 0 for a in f86) or drops:
                f86_reset_ok += 1
            if r == 0:
                r0_f85_gens = f85
                r0_reset_pairs = [[round(a/1e9, 3), round(b/1e9, 3)] for a, b in drops[:8]]
    ss = max(1, train_iters // step_every)
    p_an = subprocess.run(["tilexr-straggler", "analyze-hccl", str(cap_dir), "--minimum-ns", "10000", "--marker-noise-ns", "1000"], capture_output=True, text=True, timeout=300)
    an_st = "other"
    try: an_st = str(json.loads(p_an.stdout).get("status", "unknown"))
    except Exception:
        if '"status": "complete"' in (p_an.stdout or ""): an_st = "complete"
    pf = {"skipped": True}
    if run_perfetto:
        pf_p = cap_dir.parent / f"{cap_dir.name}.perfetto.json"
        p_pf = subprocess.run(["tilexr-straggler", "export-perfetto", str(cap_dir), "--output", str(pf_p)], capture_output=True, text=True, timeout=300)
        ok_pf, sz, evs = False, 0, None
        if p_pf.returncode == 0 and pf_p.is_file():
            sz = pf_p.stat().st_size
            if sz <= 400 * 1024 * 1024:
                obj = json.loads(pf_p.read_text(encoding="utf-8"))
                ok_pf = isinstance(obj, dict) and "traceEvents" in obj
                evs = len(obj.get("traceEvents", [])) if ok_pf else 0
            else:
                with pf_p.open("rb") as f:
                    hd = f.read(128); f.seek(max(0, sz - 64)); tl = f.read(64)
                ok_pf = (b"traceEvents" in hd) and tl.rstrip().endswith(b"}")
        pf = {"rc": p_pf.returncode, "valid": ok_pf, "size": sz, "events": evs}
    out.update({
        "single_bin_ok": single_bin, "bin_name_global_1_ok": bin_name_ok,
        "compact_ok": compact_ok, "compact_closed_all": closed_all,
        "compact_dropped_total": dropped_total, "compact_sampled_out_total": sampled_out_total,
        "compact_shifts": sorted(x for x in shifts if x is not None), "compact_errs": compact_errs[:5],
        "total_bytes": total_bytes, "total_ops": total_ops,
        "b_per_op": round(total_bytes / total_ops, 3) if total_ops else None,
        "kib_per_rank_step": round(total_bytes / world_size / ss / 1024.0, 3) if ss else None,
        "mib_per_step_all": round(total_bytes / ss / (1024.0 * 1024.0), 4) if ss else None,
        "f85_counts": sorted(f85_counts), "f85_gens_uniform": len(f85_gens_all) == 1,
        "r0_f85_gens": r0_f85_gens, "f86_counts_minmax": [min(f86_counts), max(f86_counts)] if f86_counts else [],
        "f86_reset_ok_ranks": f86_reset_ok, "r0_reset_pairs_s": r0_reset_pairs,
        "analyze_rc": p_an.returncode, "analyze_status": an_st, "perfetto": pf,
    })

print("BINSP")
print(json.dumps(out))
print("EINSP")
'''


def _clean(text: object, limit: int = 500) -> str:
    s = str(text).replace("\r\n", "\n").replace("\r", "\n")
    s = CTRL_RE.sub("?", s)
    return s if len(s) <= limit else s[:limit] + "...[trunc]"


def _gw_cmd(ssh_bin, key_path, host, port):
    return [
        ssh_bin, "-F", "none", "-T", "-i", key_path, "-p", str(int(port)),
        "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
        "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=30", "-o", "ServerAliveCountMax=30",
        "-o", "LogLevel=ERROR", f"root@{host}",
    ]


def _ssh_exec(ssh_base, remote_cmd, stdin_bytes, timeout=60):
    return subprocess.run(ssh_base + [remote_cmd], input=stdin_bytes, capture_output=True, timeout=timeout, creationflags=NO_WIN)


def _extract(so: str, btag: str, etag: str):
    if f"{btag}\n" in so and etag in so:
        return json.loads(so.split(f"{btag}\n", 1)[1].split(etag, 1)[0].strip())
    return None


def _probe_job(ssh_base, py_bin, l1_prefix, exp_ver, want_rank_entries, want_env):
    code = (
        "import concurrent.futures, importlib.metadata as md, json, os, re, subprocess\n"
        "from pathlib import Path\n"
        "vc = [h.strip() for h in os.environ.get('VC_WORKER_HOSTS','').split(',') if h.strip()]\n"
        "rt = json.loads(Path('/user/config/jobstart_hccl.json').read_bytes())\n"
        "by_r = {int(str(d['rank_id'])): d for d in rt.get('rank_list',[])}\n"
        "nodes = []\n"
        "for ni, h in enumerate(vc):\n"
        "  l1 = next((str(lv.get('net_instance_id')) for lv in by_r[ni*8].get('level_list',[]) if int(lv.get('net_layer'))==1), '')\n"
        f"  if {l1_prefix!r} and not l1.startswith({l1_prefix!r}): continue\n"
        "  nodes.append((ni, h, l1))\n"
        "c = (\n"
        "  'import importlib.metadata as md, json, os, re, subprocess\\n'\n"
        "  's=subprocess.run([\"npu-smi\",\"info\"],capture_output=True,text=True,timeout=10).stdout\\n'\n"
        "  'idle=sum(1 for l in s.splitlines() if \"No running processes found in NPU\" in l)\\n'\n"
        "  'eth0=\"\"\\n'\n"
        "  'for l in subprocess.run([\"ip\",\"-4\",\"-o\",\"addr\",\"show\",\"eth0\"],capture_output=True,text=True,timeout=5).stdout.splitlines():\\n'\n"
        "  '  ps=l.split()\\n'\n"
        "  '  if len(ps)>=4: eth0=ps[3].split(\"/\")[0]\\n'\n"
        "  'try: v=md.version(\"tilexr-straggler\")\\n'\n"
        "  'except Exception: v=None\\n'\n"
        "  'left=[]\\n'\n"
        "  'for p in os.listdir(\"/proc\"):\\n'\n"
        "  '  if not p.isdigit() or int(p)==os.getpid(): continue\\n'\n"
        "  '  try: cmd=open(f\"/proc/{p}/cmdline\",\"rb\").read().decode(\"utf-8\",\"replace\")\\n'\n"
        "  '  except OSError: continue\\n'\n"
        "  '  if any(k in cmd for k in (\"pretrain_omni\",\"launch_omni_\",\"run_gloo_xsp\")): left.append(int(p))\\n'\n"
        "  'print(\"BN\"); print(json.dumps({\"idle\":idle,\"eth0\":eth0,\"ver\":v,\"left\":left})); print(\"EN\")\\n'\n"
        ")\n"
        "def one(it):\n"
        "  ni, h, l1 = it\n"
        f"  av = [{py_bin!r},'-B','-'] if ni==0 else ['ssh','-F','none','-T','-i','/root/.ssh/id_rsa','-p','2222','-o','StrictHostKeyChecking=no','-o','UserKnownHostsFile=/dev/null','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','LogLevel=ERROR',f'root@{{h}}',{py_bin!r}+' -B -']\n"
        "  try:\n"
        "    r=subprocess.run(av,input=c,capture_output=True,text=True,timeout=25)\n"
        "    so=(r.stdout or '').replace('\\r','')\n"
        "    if 'BN\\n' in so and 'EN' in so:\n"
        "      d=json.loads(so.split('BN\\n',1)[1].split('EN',1)[0].strip())\n"
        "      return ni, {'ok':True,'host':h,'l1':l1,**d}\n"
        "  except Exception as e:\n"
        "    return ni, {'ok':False,'err':str(e)[:80]}\n"
        "  return ni, {'ok':False,'rc':r.returncode}\n"
        "with concurrent.futures.ThreadPoolExecutor(max_workers=max(1,len(nodes))) as ex:\n"
        "  res = dict(ex.map(one, nodes))\n"
        "inh = {}\n"
        f"if {want_env!r}:\n"
        "  for k in ('LD_LIBRARY_PATH','PYTHONPATH','ASCEND_HOME_PATH','ASCEND_TOOLKIT_HOME','ASCEND_OPP_PATH','ASCEND_CUSTOM_OPP_PATH','ATB_HOME_PATH','ASCEND_AICPU_PATH','TOOLCHAIN_HOME','PATH'):\n"
        "    if os.environ.get(k): inh[k] = os.environ[k]\n"
        "ents = {}\n"
        f"if {want_rank_entries!r}:\n"
        "  for ni, _h, _l1 in nodes:\n"
        "    ents[str(ni)] = [by_r[ni*8+dv] for dv in range(8)]\n"
        "print('BPJ'); print(json.dumps({'nodes':{str(k):v for k,v in sorted(res.items())},'inh':inh,'ents':ents})); print('EPJ')\n"
    )
    r = _ssh_exec(ssh_base, f"{py_bin} -B -", code.encode("utf-8"), timeout=60)
    return _extract(r.stdout.decode("utf-8", "replace").replace("\r", ""), "BPJ", "EPJ")


def _run_remote_node(ssh_base, is_local_w0, host, script, timeout):
    hop = f"ssh -F none -T -i /root/.ssh/id_rsa -p 2222 -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o BatchMode=yes -o ConnectTimeout=10 -o LogLevel=ERROR root@{host} 'bash -s'"
    cmd = ssh_base + (["bash -s"] if is_local_w0 else [hop])
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WIN)
    proc.stdin.write(script.replace("\r\n", "\n").encode("utf-8"))
    proc.stdin.close()
    t0 = time.monotonic()
    try:
        so_b, se_b = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.communicate(timeout=5)
        except Exception:
            pass
        return 124, round(time.monotonic() - t0, 2), "timeout"
    so = (so_b or b"").decode("utf-8", "replace").replace("\r", "")
    se = (se_b or b"").decode("utf-8", "replace").replace("\r", "")
    m = re.search(r"__NODE_RC=(\d+)", so)
    rc = int(m.group(1)) if m else (proc.returncode if proc.returncode is not None else -1)
    tail = ""
    if rc != 0:
        if "__TAIL_B\n" in so and "__TAIL_E" in so:
            tail = so.split("__TAIL_B\n", 1)[1].split("__TAIL_E", 1)[0].strip()[-400:]
        else:
            tail = se[-250:]
    return rc, round(time.monotonic() - t0, 2), tail


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    ns = parser.parse_args()
    try:
        args = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        ssh_bin = args.get("ssh_bin") or shutil.which("ssh") or "ssh"
        if not Path(ssh_bin).is_file():
            ssh_bin = shutil.which("ssh") or ssh_bin
        host = args["entry_host"]
        key_path = args["key_path"]
        cfg = args["cfg"]
        py_bin = cfg["python_bin"]
        py_dir = str(Path(py_bin).parent).replace("\\", "/")
        exp_ver = cfg.get("expected_ver", "0.2.7")
        per_sp = int(cfg.get("per_sp", 2))
        run_root = cfg["run_root"]
        mode = cfg["mode"]

        ssh_a = _gw_cmd(ssh_bin, key_path, host, args["spa_port"])
        ssh_b = _gw_cmd(ssh_bin, key_path, host, args["spb_port"])

        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            fa = ex.submit(_probe_job, ssh_a, py_bin, cfg["spa_l1_prefix"], exp_ver, True, True)
            fb = ex.submit(_probe_job, ssh_b, py_bin, cfg["spb_l1_prefix"], exp_ver, True, False)
            pa, pb = fa.result(), fb.result()

        if not pa or not pb:
            sys.stdout.write(json.dumps({"aborted": "probe_failed", "pa": bool(pa), "pb": bool(pb)}) + "\n")
            return 0

        idle_a = [int(k) for k, v in sorted(pa["nodes"].items(), key=lambda kv: int(kv[0])) if v.get("ok") and v.get("idle") == 8 and v.get("ver") == exp_ver and not v.get("left")]
        idle_b = [int(k) for k, v in sorted(pb["nodes"].items(), key=lambda kv: int(kv[0])) if v.get("ok") and v.get("idle") == 8 and v.get("ver") == exp_ver and not v.get("left")]
        if len(idle_a) < per_sp or len(idle_b) < per_sp:
            sys.stdout.write(json.dumps({"aborted": "insufficient_idle", "need_per_sp": per_sp, "idle_a": idle_a, "idle_b": idle_b}) + "\n")
            return 0

        chosen_a = idle_a[:per_sp]
        chosen_b = idle_b[:per_sp]
        world_size = per_sp * 2 * 8

        # Build merged v2.0 cross-superpod ranktable on shared SFS Turbo
        rl_merged = []
        rid = 0
        for wi in chosen_a:
            for d in pa["ents"][str(wi)]:
                nd = dict(d); nd["rank_id"] = rid; rl_merged.append(nd); rid += 1
        for wi in chosen_b:
            for d in pb["ents"][str(wi)]:
                nd = dict(d); nd["rank_id"] = rid; rl_merged.append(nd); rid += 1
        rt_merged = {"version": "2.0", "data_version": "1", "status": "completed", "rank_count": len(rl_merged), "rank_list": rl_merged}
        rt_path = f"{run_root}/jobstart_hccl_crosssp.json"

        # Fetch reference pangu_args if PanGu mode
        prep_code = (
            "import base64, json\n"
            "from pathlib import Path\n"
            f"d = Path({run_root!r}); d.mkdir(parents=True, exist_ok=True)\n"
            f"Path({rt_path!r}).write_bytes(base64.b64decode({base64.b64encode(json.dumps(rt_merged).encode()).decode()!r}))\n"
            f"plib = __import__('subprocess').run([{py_dir + '/tilexr-straggler'!r},'probe-lib'],capture_output=True,text=True,timeout=15).stdout.strip()\n"
            "pargs = []\n"
            f"if {bool(cfg.get('load_args_from_cfg'))!r}:\n"
            f"  pargs = json.loads(Path({cfg.get('load_args_from_cfg','')!r}).read_text())['pangu_args']\n"
            "print('BPR'); print(json.dumps({'plib': plib, 'pargs': pargs})); print('EPR')\n"
        )
        pr_res = _ssh_exec(ssh_a, f"{py_bin} -B -", prep_code.encode("utf-8"), timeout=30)
        prep_info = _extract(pr_res.stdout.decode("utf-8", "replace").replace("\r", ""), "BPR", "EPR")
        if not prep_info or not prep_info.get("plib"):
            sys.stdout.write(json.dumps({"aborted": "prep_failed", "tail": _clean(pr_res.stdout.decode("utf-8", "replace")[-200:], 200)}) + "\n")
            return 0
        plib = prep_info["plib"]
        pargs = prep_info["pargs"]

        # Inherit Ascend env cleanly from SP-A worker-0
        inh = dict(pa["inh"])
        inh["PATH"] = f"{py_dir}:" + inh.get("PATH", "")
        asc_keys = ("LD_LIBRARY_PATH", "ASCEND_HOME_PATH", "ASCEND_TOOLKIT_HOME", "ASCEND_OPP_PATH", "ASCEND_CUSTOM_OPP_PATH", "ATB_HOME_PATH", "ASCEND_AICPU_PATH", "TOOLCHAIN_HOME", "PATH")
        asc_exports = [f"export {k}={shlex.quote(inh[k])}" for k in asc_keys if inh.get(k)]
        psrc = cfg.get("pangu_source", "")
        base_py = inh.get("PYTHONPATH", "")
        full_py = f"{psrc}:{base_py}" if (psrc and base_py) else psrc

        master_addr = pa["nodes"][str(chosen_a[0])]["eth0"]
        port_cursor = int(cfg.get("base_master_port", 29850))
        all_nodes = [(nr, ssh_a, wi == 0, pa["nodes"][str(wi)]["host"]) for nr, wi in enumerate(chosen_a)] + \
                    [(per_sp + nr, ssh_b, False, pb["nodes"][str(wi)]["host"]) for nr, wi in enumerate(chosen_b)]

        result = {
            "mode": mode, "run_root": run_root, "world_size": world_size, "per_sp": per_sp,
            "spa_indices": chosen_a, "spb_indices": chosen_b, "master_addr": master_addr,
            "spa_l1": pa["nodes"][str(chosen_a[0])]["l1"][:16],
            "spb_l1": pb["nodes"][str(chosen_b[0])]["l1"][:16],
        }

        rounds_out = []
        raw_losses = {}
        rounds_spec = cfg["rounds"] if mode != "gloo" else [{"tag": "gloo_xsp", "enable_tilexr": True, "iters": 5, "step_every": 1, "extra_env": {"TILEXR_DYNAMIC_RECALIBRATE_EVERY_STEPS": "2"}}]
        gloo_b64 = base64.b64encode(GLOO_CHILD_PY.encode("utf-8")).decode("ascii")

        for spec in rounds_spec:
            tag = spec["tag"]
            en = bool(spec["enable_tilexr"])
            iters = int(spec["iters"])
            ev = int(spec.get("step_every", 10))
            ex_env = dict(spec.get("extra_env") or {})
            trig_plan = list(spec.get("trigger_plan") or [])
            mport = port_cursor
            port_cursor += 11
            rdir = f"{run_root}/{tag}"
            ldir = f"{rdir}/logs"
            cdir = f"{rdir}/capture"

            # Prepare fresh log/capture dirs via SP-A
            mk = f"rm -rf {shlex.quote(cdir)} {shlex.quote(ldir)}; mkdir -p {shlex.quote(ldir)}"
            _ssh_exec(ssh_a, mk, b"", timeout=20)

            # Optional live trigger watcher running on SP-A worker-0 (shared SFS Turbo!)
            trig_proc = None
            trig_out_file = f"{rdir}/trig_events.json"
            if trig_plan:
                tp_json = json.dumps(trig_plan)
                watch_py = (
                    "import json, os, re, time\n"
                    "from pathlib import Path\n"
                    f"ldir = Path({ldir!r}); cdir = Path({cdir!r}); plan = json.loads({tp_json!r})\n"
                    "it_re = re.compile(r'iteration\\s+(\\d+)\\s*/\\s*\\d+')\n"
                    "t0 = time.monotonic(); idx = 0; evs = []\n"
                    "deadline = t0 + 300\n"
                    "while idx < len(plan) and time.monotonic() < deadline:\n"
                    "  mx = 0\n"
                    "  for lp in ldir.glob('node*.log'):\n"
                    "    try: txt = lp.read_text(encoding='utf-8', errors='replace')\n"
                    "    except OSError: continue\n"
                    "    for m in it_re.finditer(txt):\n"
                    "      v = int(m.group(1))\n"
                    "      if v > mx: mx = v\n"
                    "  tgt = plan[idx]\n"
                    "  if mx >= int(tgt['at_iter']) and cdir.is_dir():\n"
                    "    tmp = cdir / '.trigger.tmp'; dst = cdir / '.trigger'\n"
                    "    tmp.write_text(tgt['content'], encoding='utf-8')\n"
                    "    os.replace(str(tmp), str(dst))\n"
                    "    evs.append({'name': tgt['name'], 'at_iter': tgt['at_iter'], 'seen_max_iter': mx, 'wall_s': round(time.monotonic()-t0, 3)})\n"
                    "    idx += 1; continue\n"
                    "  time.sleep(0.10)\n"
                    f"Path({trig_out_file!r}).write_text(json.dumps(evs), encoding='utf-8')\n"
                )
                tp_cmd = ssh_a + [f"{py_bin} -B -"]
                trig_proc = subprocess.Popen(tp_cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WIN)
                trig_proc.stdin.write(watch_py.replace("\r\n", "\n").encode("utf-8"))
                trig_proc.stdin.close()

            def build_script(nr):
                lf = f"{ldir}/node{nr}.log"
                lf_loc = f"{cfg['local_tmp_root']}/run_{tag}_n{nr}.log"
                plog = f"{cfg['local_tmp_root']}/plog/{tag}_n{nr}"
                pc = f"{cfg['local_tmp_root']}/pycache/{tag}_n{nr}"
                unset_ks = list(ENV_UNSET) + ([] if en else ["LD_PRELOAD"])
                lines = [
                    "set -uo pipefail",
                    f"mkdir -p {cfg['local_tmp_root']!r} {plog!r} {pc!r} {ldir!r}",
                    f"ls {shlex.quote(run_root)} >/dev/null 2>&1 || true",
                    "source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1 || true",
                    *asc_exports,
                    *[f"unset {k} || true" for k in unset_ks],
                    f"export PYTHONPYCACHEPREFIX={pc!r}",
                    f"export ASCEND_PROCESS_LOG_PATH={plog!r}",
                    f"export RANK_TABLE_FILE={rt_path!r}",
                    "export GLOO_SOCKET_IFNAME=eth0",
                    "export PYTHONUNBUFFERED=1",
                ]
                if en:
                    lines.append(f"export LD_PRELOAD={plib!r}")
                    for ek, evv in sorted(ex_env.items()):
                        lines.append(f"export {ek}={shlex.quote(str(evv))}")
                lines.append(f"env | grep -E '^(LD_PRELOAD|TILEXR_|IBV_|RDMAV_|PANGU_TILEXR_)' | sort > {shlex.quote(f'{ldir}/env{nr}.txt')} || true")
                if mode == "gloo":
                    lp = f"{cfg['local_tmp_root']}/run_gloo_xsp_{tag}_n{nr}.py"
                    lines.append(f"{py_bin} -B -c \"import base64; open({lp!r},'wb').write(base64.b64decode({gloo_b64!r}))\"")
                    lines.append(f"rm -f {shlex.quote(lf_loc)}")
                    lines.append(f"timeout -k 5 150 {py_dir}/torchrun --nnodes={len(all_nodes)} --nproc_per_node=8 --node_rank={nr} --master_addr={master_addr} --master_port={mport} {shlex.quote(lp)} {shlex.quote(cdir)} >{shlex.quote(lf_loc)} 2>&1")
                else:
                    lp = f"{cfg['local_tmp_root']}/launch_omni_xsp_{tag}_n{nr}.py"
                    eargs = list(pargs) + ["--train-iters", str(iters), "--seed", "42", "--log-interval", "1"]
                    eargs += (["--enable-tilexr", "--tilexr-capture-dir", cdir, "--tilexr-probe-step-every", str(ev)] if en else ["--disable-tilexr"])
                    lines += [
                        f"cd {psrc!r}",
                        f"export PYTHONPATH={full_py!r}:\"${{PYTHONPATH:-}}\"",
                        "export HCCL_DETERMINISTIC=true",
                        "export TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1",
                        "export HCCL_WHITELIST_DISABLE=1",
                        "export HCCL_SOCKET_IFNAME=eth0",
                        "export CUDA_DEVICE_MAX_CONNECTIONS=1",
                        f"cat <<'EOF_TXR_L' > {lp!r}",
                        "import runpy, sys",
                        "import cann_ops_nn  # noqa: F401",
                        "import torch, torch_npu  # noqa: F401",
                        "assert hasattr(torch.ops.cann_ops_nn, 'swiglu_group')",
                        "_og = torch.cuda.get_device_capability",
                        "torch.cuda.get_device_capability = lambda d=None: (0,0) if _og(d) is None else _og(d)",
                        "if hasattr(torch,'npu') and hasattr(torch.npu,'get_device_capability'):",
                        "    _on = torch.npu.get_device_capability",
                        "    torch.npu.get_device_capability = lambda d=None: (0,0) if _on(d) is None else _on(d)",
                        "from PanGu.data_pipeline.tokenizer import tokenizer as _t",
                        "if hasattr(_t,'_NullTokenizer'):",
                        "    _N=_t._NullTokenizer",
                        "    if not hasattr(_N,'unique_identifiers'): _N.unique_identifiers=property(lambda s:{'class':'NullTokenizer','vocab_size':s.vocab_size})",
                        "    if not hasattr(_N,'pad'): _N.pad=property(lambda s:s._eos_id)",
                        "    if not hasattr(_N,'eos'): _N.eos=property(lambda s:s._eos_id)",
                        "if hasattr(_t,'TokenizerAdaptor'):",
                        "    _A=_t.TokenizerAdaptor",
                        "    if not hasattr(_A,'pad'): _A.pad=property(lambda s:getattr(s.tokenizer,'pad',s.eod))",
                        "    if not hasattr(_A,'eos'): _A.eos=property(lambda s:getattr(s.tokenizer,'eos',s.eod))",
                        "sys.argv = ['PanGu.entrypoints.pretrain_omni'] + sys.argv[1:]",
                        "runpy.run_module('PanGu.entrypoints.pretrain_omni', run_name='__main__')",
                        "EOF_TXR_L",
                        f"rm -f {shlex.quote(lf_loc)}",
                        f"{py_dir}/torchrun --nnodes={len(all_nodes)} --nproc_per_node=8 --node_rank={nr} --master_addr={master_addr} --master_port={mport} {shlex.quote(lp)} {' '.join(shlex.quote(str(x)) for x in eargs)} >{shlex.quote(lf)} 2>&1",
                    ]
                lines += [
                    "RC=$?",
                    f"if [ -f {shlex.quote(lf_loc)} ]; then cp -f {shlex.quote(lf_loc)} {shlex.quote(lf)} 2>/dev/null || true; fi",
                    f"if [ \"$RC\" -ne 0 ]; then echo '__TAIL_B'; tail -c 800 {shlex.quote(lf)} 2>/dev/null || true; echo ''; echo '__TAIL_E'; fi",
                    'echo "__NODE_RC=$RC"',
                    "exit $RC",
                ]
                return "\n".join(lines) + "\n"

            t0 = time.monotonic()
            node_res = {}
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(all_nodes)) as ex:
                futs = {ex.submit(_run_remote_node, sb, is_w0, h, build_script(nr), int(cfg.get("round_timeout", 360))): nr for nr, sb, is_w0, h in all_nodes}
                for fut in concurrent.futures.as_completed(futs):
                    nr = futs[fut]
                    rc, dt, serr = fut.result()
                    node_res[str(nr)] = {"rc": rc, "wall_s": dt, **({"err": _clean(serr, 200)} if serr else {})}
            if trig_proc is not None:
                try:
                    trig_proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    trig_proc.kill()
            wall_s = round(time.monotonic() - t0, 2)
            all_ok = all(v["rc"] == 0 for v in node_res.values())

            # Read logs/env/losses/trigger_events via SP-A (shared SFS Turbo)
            log_parse_py = (
                "import json, re, statistics\n"
                "from pathlib import Path\n"
                f"ldir = Path({ldir!r}); tp = Path({trig_out_file!r})\n"
                "it_re = re.compile(r'iteration\\s+(\\d+)\\s*/\\s*\\d+')\n"
                "losses, times, tails, warns = {}, [], {}, []\n"
                "child_err = False\n"
                "for lp in sorted(ldir.glob('node*.log')):\n"
                "  txt = lp.read_text(encoding='utf-8', errors='replace')\n"
                "  if 'ChildFailedError' in txt or 'ERR99999' in txt: child_err = True\n"
                "  if not losses:\n"
                "    for ln in txt.splitlines():\n"
                "      mi = it_re.search(ln)\n"
                "      if not mi: continue\n"
                "      it = int(mi.group(1))\n"
                "      ml = re.search(r'lm loss\\s*:\\s*([0-9.eE+-]+)', ln) or re.search(r'\\bloss\\s*:\\s*([0-9.eE+-]+)', ln)\n"
                "      if ml: losses[it] = ml.group(1)\n"
                "      mt = re.search(r'elapsed time per iteration \\(ms\\)\\s*:\\s*([0-9.eE+-]+)', ln)\n"
                "      if mt: times.append((it, float(mt.group(1))))\n"
                "  if not warns:\n"
                "    hs = [ln.strip()[:180] for ln in txt.splitlines() if '动态触发文件' in ln or 'no-op' in ln]\n"
                "    if hs: warns = hs[:10]\n"
                "  if len(tails) < 2 and ('Traceback' in txt or 'Error' in txt or 'EI00' in txt):\n"
                "    tails[lp.stem] = txt[-550:]\n"
                "env0 = (ldir/'env0.txt').read_text(errors='replace').splitlines()[:16] if (ldir/'env0.txt').is_file() else []\n"
                "evs = json.loads(tp.read_text()) if tp.is_file() else []\n"
                "def st(pred):\n"
                "  vs = [t for it,t in times if pred(it)]\n"
                "  return {'n':len(vs),'mean':round(statistics.mean(vs),3),'median':round(statistics.median(vs),3),'stdev':round(statistics.stdev(vs),3) if len(vs)>1 else 0.0} if vs else None\n"
                "print('BLP'); print(json.dumps({'child_err':child_err,'env0':env0,'loss_count':len(losses),'losses':losses,'all':st(lambda k:True),'steady':st(lambda k:k>5),'nonpoll20':st(lambda k:k>5 and k%20!=0),'trig_events':evs,'trig_warns':warns,'tails':tails})); print('ELP')\n"
            )
            lp_r = _ssh_exec(ssh_a, f"{py_bin} -B -", log_parse_py.encode("utf-8"), timeout=45)
            lp_info = _extract(lp_r.stdout.decode("utf-8", "replace").replace("\r", ""), "BLP", "ELP") or {}
            if lp_info.get("child_err"):
                all_ok = False
            raw_losses[tag] = lp_info.pop("losses", {})

            r_entry = {
                "tag": tag, "enable_tilexr": en, "iters": iters, "step_every": ev,
                "master_port": mport, "all_ok": all_ok, "wall_s": wall_s,
                "node_rcs": {k: v["rc"] for k, v in sorted(node_res.items(), key=lambda kv: int(kv[0]))},
                "node_errs": {k: v["err"] for k, v in sorted(node_res.items(), key=lambda kv: int(kv[0])) if v.get("err")},
                "env0": lp_info.get("env0", []),
                "loss_count": lp_info.get("loss_count", 0),
                "times_all": lp_info.get("all"),
                "times_steady_gt5": lp_info.get("steady"),
                "times_nonpoll20_gt5": lp_info.get("nonpoll20"),
                "trigger_events": lp_info.get("trig_events", []),
                "trigger_warns": lp_info.get("trig_warns", []),
                "fail_tails": {} if all_ok else lp_info.get("tails", {}),
            }

            if en and all_ok:
                icfg = json.dumps({"mode": mode, "cap_dir": cdir, "world_size": world_size, "step_every": ev, "train_iters": iters, "run_perfetto": bool(spec.get("run_perfetto", False))})
                ir = _ssh_exec(ssh_a, f"{py_bin} -B - '{icfg}'", INSPECT_PY.encode("utf-8"), timeout=360)
                cap_info = _extract(ir.stdout.decode("utf-8", "replace").replace("\r", ""), "BINSP", "EINSP")
                r_entry["capture"] = cap_info if cap_info else {"err": _clean(ir.stderr.decode("utf-8", "replace"), 300)}

            rounds_out.append(r_entry)
            if not all_ok:
                result["aborted"] = f"round_{tag}_failed"
                break

        # Cross-round loss comparisons
        by_tag = {r["tag"]: r for r in rounds_out}
        base_tag = cfg.get("loss_baseline_tag")
        lcmp = {}
        if base_tag and base_tag in raw_losses:
            bl = raw_losses[base_tag]
            for tg, rl in raw_losses.items():
                if tg == base_tag: continue
                ks = sorted(set(rl) & set(bl), key=lambda x: int(x))
                lcmp[tg] = {"compared": len(ks), "mismatch": sum(1 for k in ks if rl[k] != bl[k])}
        if "D2" in raw_losses and "A40" in raw_losses:
            d2l, a40l = raw_losses["D2"], raw_losses["A40"]
            ks = sorted(set(d2l) & set(a40l), key=lambda x: int(x))
            lcmp["D2_vs_A40"] = {"compared": len(ks), "mismatch": sum(1 for k in ks if d2l[k] != a40l[k])}
        result["loss_cmp"] = lcmp

        # Symmetric overheads for D3
        def _sym(c_t, l_t, r_t, bucket):
            if not all(t in by_tag for t in (c_t, l_t, r_t)): return None
            cm, lm, rm = [(by_tag[t].get(bucket) or {}).get("mean") for t in (c_t, l_t, r_t)]
            cd, ld, rd = [(by_tag[t].get(bucket) or {}).get("median") for t in (c_t, l_t, r_t)]
            o = {}
            if cm and lm and rm:
                b = 0.5 * (lm + rm); o["mean_pct"] = round((cm - b) / b * 100.0, 4); o["delta_mean_ms"] = round(cm - b, 3)
            if cd and ld and rd:
                b = 0.5 * (ld + rd); o["median_pct"] = round((cd - b) / b * 100.0, 4); o["delta_median_ms"] = round(cd - b, 3)
            return o
        ov = {}
        if mode == "pangu_d3":
            ov["C_default_vs_A1A2_steady"] = _sym("C_default", "A1", "A2", "times_steady_gt5")
            ov["C_default_vs_A1A2_all"] = _sym("C_default", "A1", "A2", "times_all")
            ov["C_sync20_vs_A2A3_steady"] = _sym("C_sync20", "A2", "A3", "times_steady_gt5")
            ov["C_sync20_vs_A2A3_nonpoll20"] = _sym("C_sync20", "A2", "A3", "times_nonpoll20_gt5")
            ov["C_sync20_vs_A2A3_all"] = _sym("C_sync20", "A2", "A3", "times_all")
        result["overheads"] = ov
        result["rounds"] = rounds_out

        # Post-run idle & leftover check on touched SP-A and SP-B subsets
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            fa = ex.submit(_probe_job, ssh_a, py_bin, cfg["spa_l1_prefix"], exp_ver, False, False)
            fb = ex.submit(_probe_job, ssh_b, py_bin, cfg["spb_l1_prefix"], exp_ver, False, False)
            p2a, p2b = fa.result(), fb.result()
        ok_a = sum(1 for wi in chosen_a if p2a and p2a["nodes"].get(str(wi), {}).get("idle") == 8 and not p2a["nodes"][str(wi)].get("left"))
        ok_b = sum(1 for wi in chosen_b if p2b and p2b["nodes"].get(str(wi), {}).get("idle") == 8 and not p2b["nodes"][str(wi)].get("left"))
        result["post_idle"] = {"spa_ok": f"{ok_a}/{len(chosen_a)}", "spb_ok": f"{ok_b}/{len(chosen_b)}"}

        sys.stdout.write(json.dumps(result, ensure_ascii=True, separators=(",", ":")) + "\n")
        return 0
    except Exception as exc:
        sys.stdout.write(json.dumps({"error": type(exc).__name__, "detail": _clean(exc, 300)}) + "\n")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
