#!/usr/bin/env python3
"""Run SilentEmotion/DeepGEMM-Ascend-private (codex/pr43-urma-m128, 409f609)
64P BS1024 LL1 balanced MTE-Dispatch + Native-URMA-Combine V0 vs V5 back-to-back
with 50 warmups, 100 measured iterations, device profiling timer ON + msprof FFTS samples,
always restoring train.py on worker-0..7, and pulling compact profiling summaries/traces to green PC."""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import time

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import ma_cluster_exec  # noqa: E402

CHECKER_PATH = Path("D:/4_脚本工具/check_npu_idle.py")
WORKER_INFO_PATH = Path("D:/4_脚本工具/worker_info.json")


def fail(payload: dict) -> int:
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    enc = text.encode("utf-8")
    if len(enc) > 2700:
        text = enc[:2650].decode("utf-8", errors="ignore") + "...[truncated]"
    sys.stderr.write(text + "\n")
    return 1


def run_all_workers(ssh_bin: str, entry: dict, key_file: Path, workers: list[dict], script: str,
                    timeout: int, worker_timeout: int, out_limit: int = 12000) -> dict:
    bash_b64 = base64.b64encode(script.encode("utf-8")).decode("ascii")
    py_src = (
        ma_cluster_exec.ALL_WORKERS_RUNNER
        .replace("__WORKERS__", repr(workers))
        .replace("__BASH_B64__", repr(bash_b64))
        .replace("__WORKER_TIMEOUT__", repr(worker_timeout))
        .replace("__OUT_LIMIT__", repr(out_limit))
    )
    py_b64 = base64.b64encode(py_src.encode("utf-8")).decode("ascii")
    remote_cmd = f"python3 -c \"import base64; exec(base64.b64decode('{py_b64}').decode('utf-8'))\""
    res = ma_cluster_exec.run_entry_ssh(ssh_bin, entry, key_file, remote_cmd, timeout=timeout)
    lines = [ln for ln in res["stdout"].splitlines() if ln.startswith("__MA_EXEC_JSON__")]
    if not lines:
        return {
            "all_ok": False,
            "ssh_rc": res["rc"],
            "timed_out": res["timed_out"],
            "stderr": res["stderr"][-800:],
            "stdout": res["stdout"][-500:],
            "workers": [],
        }
    data = json.loads(lines[-1].removeprefix("__MA_EXEC_JSON__"))
    data["entry_elapsed_s"] = res["elapsed_s"]
    return data


def poll_once(cfg_path: Path, timeout: int = 45) -> dict:
    p = subprocess.run(
        [sys.executable, str(CHECKER_PATH), "--config", str(cfg_path), "--json"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
    )
    if p.returncode != 0:
        return {"ok": False, "error": p.stderr.strip()[-400:] or f"rc={p.returncode}"}
    data = json.loads(p.stdout)
    data["ok"] = True
    return data


def analyze_poll(data: dict) -> tuple[bool, int, int, dict]:
    if not data.get("ok"):
        return False, 0, 0, {"poll_error": data.get("error", "unknown")}
    workers = data.get("workers") or []
    external_busy = {}
    ready_npus = 0
    total_npus = 0
    for w in workers:
        if not w.get("ok"):
            external_busy[w["name"]] = {"error": w.get("error", "unreachable")}
            continue
        t = int(w.get("total") or 0)
        total_npus += t
        busy = w.get("busy_procs") or {}
        non_ph = {k: v for k, v in busy.items() if k != "train.py(placeholder)"}
        if non_ph:
            external_busy[w["name"]] = non_ph
        else:
            ready_npus += t
    all_ready = (len(workers) == 8 and total_npus == 64 and ready_npus == 64 and not external_busy)
    return all_ready, ready_npus, total_npus, external_busy


STOP_TRAIN_SCRIPT = r'''set -euo pipefail
pkill -TERM -f '[s]ynthetic-training-20261221T022447Z/train.py' || true
for i in $(seq 1 25); do
  IDLE=$(npu-smi info | grep -c 'No running processes found in NPU' || true)
  if [ "$IDLE" -eq 8 ]; then
    echo "WORKER=$MA_WORKER_NAME IDLE_NPUS=8 WAIT_S=$i"
    exit 0
  fi
  if [ "$i" -eq 15 ]; then
    pkill -KILL -f '[s]ynthetic-training-20261221T022447Z/train.py' || true
  fi
  sleep 1
done
IDLE=$(npu-smi info | grep -c 'No running processes found in NPU' || true)
echo "WORKER=$MA_WORKER_NAME IDLE_NPUS=$IDLE"
test "$IDLE" -eq 8
'''

RESTART_TRAIN_SCRIPT = r'''set -euo pipefail
DIR=/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z
PY=/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3
set +u
source /usr/local/Ascend/cann-9.2.2/set_env.sh
set -u
cd "$DIR"
EXISTING=$(pgrep -fc '[s]ynthetic-training-20261221T022447Z/train.py' || true)
if [ "$EXISTING" -lt 8 ]; then
  pkill -TERM -f '[s]ynthetic-training-20261221T022447Z/train.py' || true
  sleep 2
  for d in 0 1 2 3 4 5 6 7; do
    nohup "$PY" "$DIR/train.py" "$d" 43200 </dev/null >>"$DIR/rank${d}.log" 2>&1 &
  done
  sleep 8
fi
PROC_CNT=$(pgrep -fc '[s]ynthetic-training-20261221T022447Z/train.py' || true)
NPU_CNT=$(npu-smi info | grep -c 'python3' || true)
echo "WORKER=$MA_WORKER_NAME TRAIN_PROCS=$PROC_CNT NPU_ACTIVE=$NPU_CNT"
test "$PROC_CNT" -eq 8
test "$NPU_CNT" -ge 8
'''


def make_pr43_script(mode: str, repo_dir: str, out_root: str, master_addr: str,
                     master_port: int, job_id: str, warmups: int, iters: int) -> str:
    union_sync = "v5" if mode.startswith("v5") else ""
    return f'''set -euo pipefail
IDLE_LINES=$(npu-smi info | grep -c 'No running processes found in NPU' || true)
if [ "$IDLE_LINES" -ne 8 ]; then
  echo "NOT_IDLE worker=$MA_WORKER_NAME idle=$IDLE_LINES"
  exit 2
fi
REPO={repo_dir}
OUT_ROOT={out_root}/{mode}
LOCAL_ROOT=/tmp/tilexr/hapi-hzy/ma-job-{job_id}
PY=/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3
mkdir -p "$LOCAL_ROOT/pr43_jit_cache" "$LOCAL_ROOT/pycache" "$LOCAL_ROOT/plog_pr43_{mode}" \\
  "$OUT_ROOT/samples" "$OUT_ROOT/timer"
export DG_JIT_CACHE_DIR="$LOCAL_ROOT/pr43_jit_cache"
export PYTHONPYCACHEPREFIX="$LOCAL_ROOT/pycache"
export ASCEND_PROCESS_LOG_PATH="$LOCAL_ROOT/plog_pr43_{mode}"
export PYTHONPATH="$REPO:$REPO/tests"
export MASTER_ADDR={master_addr}
export MASTER_PORT={master_port}
export WORLD_SIZE=8
export RANK="$MA_NODE_RANK"
export DG_PR43_UNION_SYNC={union_sync!r}
export DG_MSPROF_WARMUPS={warmups}
export DG_MSPROF_TESTS={iters}
set +u
source /usr/local/Ascend/cann-9.2.2/set_env.sh
set -u
cd "$REPO"
"$PY" tests/test_mega_moe.py \\
  --num-processes 8 \\
  --hidden 5120 --intermediate-hidden 2304 \\
  --num-experts 384 --num-topk 6 --num-tokens 1024 --num-shared-experts 1 \\
  --routing balanced \\
  --low-latency 1 \\
  --combine-policy auto \\
  --clock-align 1 \\
  --skip-baseline \\
  --profile-timer \\
  --timer-warmups {warmups} \\
  --samples-dir "$OUT_ROOT/samples" \\
  --timer-dir "$OUT_ROOT/timer" > /tmp/pr43_{mode}_n${{MA_NODE_RANK}}.log 2>&1 || {{
    echo "=== FAIL {mode} NODE ${{MA_NODE_RANK}} ==="
    tail -n 60 /tmp/pr43_{mode}_n${{MA_NODE_RANK}}.log || true
    exit 1
  }}
if [ "$MA_NODE_RANK" -eq 0 ]; then
  echo "=== PR43 {mode} RANK0 STDOUT ==="
  grep -v '^rank [1-9]' /tmp/pr43_{mode}_n0.log | tail -n 30 || true
else
  echo "PR43_{mode}_NODE_${{MA_NODE_RANK}}_PASS"
fi
'''


def analyze_pr43_on_worker0(ssh_bin: str, entry: dict, key_file: Path, out_root: str, mode: str) -> dict:
    py_code = f'''
import csv, json, math, pathlib, statistics

root = pathlib.Path({out_root!r}) / {mode!r}
sdir = root / "samples" / "case001_bs1024_shared1"
tdir = root / "timer" / "case001_bs1024_shared1"

def pct(vals, q):
    s = sorted(vals)
    idx = q * (len(s) - 1)
    lo, hi = math.floor(idx), math.ceil(idx)
    return s[lo] + (idx - lo) * (s[hi] - s[lo])

per_rank = {{}}
for r in range(64):
    fp = sdir / f"rank{{r:04d}}_msprof.csv"
    if not fp.is_file():
        continue
    vals = []
    with fp.open() as f:
        rd = csv.DictReader(f)
        for row in rd:
            for k in ("duration_us", "Duration(us)", "dur_us"):
                if k in row and row[k]:
                    vals.append(float(row[k]))
                    break
            else:
                # fallback: last numeric column
                for v in reversed(list(row.values())):
                    try:
                        vals.append(float(v))
                        break
                    except Exception:
                        pass
    if vals:
        per_rank[r] = vals

if not per_rank:
    print("__PR43_ANALYZE__" + json.dumps({{"ok": False, "error": f"no msprof csv in {{sdir}}", "files": [p.name for p in sorted(sdir.glob("*"))[:10]] if sdir.exists() else []}}))
else:
    n_ranks = len(per_rank)
    n_iters = min(len(v) for v in per_rank.values())
    all_vals = [x for v in per_rank.values() for x in v[:n_iters]]
    rank_means = {{r: statistics.fmean(v[:n_iters]) for r, v in per_rank.items()}}
    slowest_rank = max(rank_means, key=rank_means.get)
    fastest_rank = min(rank_means, key=rank_means.get)
    paired_max = [max(per_rank[r][i] for r in per_rank) for i in range(n_iters)]
    paired_min = [min(per_rank[r][i] for r in per_rank) for i in range(n_iters)]
    paired_range = [a - b for a, b in zip(paired_max, paired_min)]

    # Summarize timer CSV on slowest rank & rank 0 if present
    timer_summary = {{}}
    for label, rk in (("rank0", 0), ("slowest", slowest_rank)):
        tfp = tdir / f"rank{{rk:04d}}_timer.csv"
        if tfp.is_file():
            by_evt = {{}}
            min_c = None
            max_c = None
            with tfp.open() as f:
                rd = csv.DictReader(f)
                for row in rd:
                    fam = row.get("family") or row.get("event") or "unknown"
                    sc = int(row["start_cycle"])
                    ec = int(row["end_cycle"])
                    if min_c is None or sc < min_c:
                        min_c = sc
                    if max_c is None or ec > max_c:
                        max_c = ec
                    dur_us = (ec - sc) / 1000.0
                    by_evt.setdefault(fam, []).append(dur_us)
            timer_summary[label] = {{
                "rank": rk,
                "span_us": round((max_c - min_c) / 1000.0, 2) if min_c is not None else 0.0,
                "families": {{k: {{"cnt": len(v), "sum_us": round(sum(v), 1), "mean_us": round(statistics.fmean(v), 2), "max_us": round(max(v), 2)}} for k, v in sorted(by_evt.items())}}
            }}

    out = {{
        "ok": True,
        "mode": {mode!r},
        "ranks": n_ranks,
        "iters_per_rank": n_iters,
        "total_samples": len(all_vals),
        "pooled_mean_us": round(statistics.fmean(all_vals), 2),
        "pooled_p50_us": round(pct(all_vals, 0.5), 2),
        "pooled_p95_us": round(pct(all_vals, 0.95), 2),
        "pooled_min_us": round(min(all_vals), 2),
        "pooled_max_us": round(max(all_vals), 2),
        "paired_slowest_mean_us": round(statistics.fmean(paired_max), 2),
        "paired_slowest_p50_us": round(pct(paired_max, 0.5), 2),
        "paired_slowest_p95_us": round(pct(paired_max, 0.95), 2),
        "paired_range_p50_us": round(pct(paired_range, 0.5), 2),
        "slowest_rank": slowest_rank,
        "slowest_rank_mean_us": round(rank_means[slowest_rank], 2),
        "fastest_rank": fastest_rank,
        "fastest_rank_mean_us": round(rank_means[fastest_rank], 2),
        "timer_files_count": len(list(tdir.glob("rank*_timer.json"))) if tdir.exists() else 0,
        "timer_summary": timer_summary,
    }}
    summary_path = root / f"pr43_{{out['mode']}}_summary.json"
    summary_path.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\\n")
    print("__PR43_ANALYZE__" + json.dumps(out, ensure_ascii=False))
'''
    b64 = base64.b64encode(py_code.encode("utf-8")).decode("ascii")
    cmd = f"python3 -c \"import base64; exec(base64.b64decode('{b64}').decode('utf-8'))\""
    res = ma_cluster_exec.run_entry_ssh(ssh_bin, entry, key_file, cmd, timeout=60)
    lines = [ln for ln in res["stdout"].splitlines() if ln.startswith("__PR43_ANALYZE__")]
    if not lines:
        return {"ok": False, "rc": res["rc"], "stderr": res["stderr"][-400:], "stdout": res["stdout"][-300:]}
    return json.loads(lines[-1].removeprefix("__PR43_ANALYZE__"))


def pull_selected_traces(ssh_bin: str, entry: dict, key_file: Path, out_root: str,
                         mode: str, slowest_rank: int, local_folder: str) -> dict:
    py_code = f'''
import base64, hashlib, io, json, pathlib, tarfile
root = pathlib.Path({out_root!r}) / {mode!r}
tdir = root / "timer" / "case001_bs1024_shared1"
sdir = root / "samples" / "case001_bs1024_shared1"
picks = [
    root / f"pr43_{mode}_summary.json",
    tdir / "rank0000_timer.json",
    tdir / "rank0000_timer.csv",
    tdir / f"rank{slowest_rank:04d}_timer.json",
    tdir / f"rank{slowest_rank:04d}_timer.csv",
    sdir / "rank0000_msprof.csv",
    sdir / f"rank{slowest_rank:04d}_msprof.csv",
]
files = []
seen = set()
for p in picks:
    if p.is_file() and p.name not in seen:
        seen.add(p.name)
        files.append(p)
shas = {{p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files}}
buf = io.BytesIO()
with tarfile.open(fileobj=buf, mode="w:gz") as tf:
    for p in files:
        tf.add(p, arcname=p.name)
print("__PULL_JSON__" + json.dumps({{"shas": shas, "b64": base64.b64encode(buf.getvalue()).decode("ascii")}}))
'''
    b64 = base64.b64encode(py_code.encode("utf-8")).decode("ascii")
    remote_cmd = f"python3 -c \"import base64; exec(base64.b64decode('{b64}').decode('utf-8'))\""
    cmd = [
        ssh_bin, "-n",
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=15",
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-i", str(key_file),
        "-p", str(entry["port"]),
        f"{entry['user']}@{entry['host']}",
        remote_cmd,
    ]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
    lines = [ln for ln in p.stdout.splitlines() if ln.startswith("__PULL_JSON__")]
    if p.returncode != 0 or not lines:
        return {"ok": False, "rc": p.returncode, "error": p.stderr.strip()[-400:] or "missing __PULL_JSON__"}
    payload = json.loads(lines[-1].removeprefix("__PULL_JSON__"))
    shas = payload["shas"]
    raw_tar = base64.b64decode(payload["b64"])
    dest_dir = Path.home() / "Downloads" / local_folder / mode
    dest_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(raw_tar), mode="r:gz") as tf:
        for m in tf.getmembers():
            if not m.isfile() or "/" in m.name or "\\" in m.name or ".." in m.name:
                raise RuntimeError(f"Unsafe archive member: {m.name}")
            (dest_dir / m.name).write_bytes(tf.extractfile(m).read())
    verified = []
    for fname, exp in sorted(shas.items()):
        fp = dest_dir / fname
        act = hashlib.sha256(fp.read_bytes()).hexdigest()
        if act != exp:
            return {"ok": False, "error": f"sha mismatch on {fname}"}
        verified.append({"file": fname, "bytes": fp.stat().st_size, "sha256": act})
    return {"ok": True, "local_dir": str(dest_dir), "compressed_bytes": len(raw_tar), "files": verified}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))

    repo_dir = args["repo_dir"]
    out_root = args["out_root"]
    local_folder = args.get("local_folder", "megamoe_ep64_bs1024_pr43_409f609")
    run_modes = list(args.get("modes", ["v0", "v5"]))
    analyze_modes = list(args.get("analyze_modes", run_modes))
    warmups = int(args.get("warmups", 50))
    iters = int(args.get("iterations", 100))
    max_wait_s = int(args.get("max_wait_seconds", 900))
    poll_interval_s = int(args.get("poll_interval_seconds", 5))
    stable_required = int(args.get("stable_polls", 2))

    cfg = json.loads(WORKER_INFO_PATH.read_text(encoding="utf-8-sig"))
    job_id = cfg["job_id"]
    entry = cfg["entry"]
    workers = args.get("workers") or cfg["workers"]
    poll_cfg_path = WORKER_INFO_PATH
    if args.get("workers"):
        override_cfg = dict(cfg, workers=workers)
        poll_cfg_path = Path(args.get("override_cfg_path", "D:/4_脚本工具/_tmp_crosspod_worker_info.json"))
        poll_cfg_path.write_text(json.dumps(override_cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    master_addr = workers[0]["ip"]
    key_file = ma_cluster_exec.locate_key(cfg["key_pair"])
    ssh_bin = ma_cluster_exec.pick_ssh_bin()

    # Phase 1: wait for 64/64 NPUs free of external workloads
    t0 = time.monotonic()
    polls = 0
    consec = 0
    last_strict_idle = 0
    last_ext = {}
    while True:
        polls += 1
        snap = poll_once(poll_cfg_path, timeout=45)
        ok, ready_npus, total_npus, ext = analyze_poll(snap)
        last_ext = ext
        last_strict_idle = int(snap.get("idle_npus", 0)) if snap.get("ok") else 0
        if ok:
            consec += 1
            if consec >= stable_required:
                break
        else:
            consec = 0
        if time.monotonic() - t0 >= max_wait_s:
            return fail({"stage": "wait_idle_timeout", "polls": polls, "external_busy": last_ext})
        time.sleep(poll_interval_s)
    wait_elapsed = round(time.monotonic() - t0, 2)

    stop_info = {"skipped": True}
    if last_strict_idle < 64:
        stop_res = run_all_workers(ssh_bin, entry, key_file, workers, STOP_TRAIN_SCRIPT, timeout=90, worker_timeout=60, out_limit=1000)
        stop_info = {"all_ok": stop_res.get("all_ok"), "elapsed_s": stop_res.get("entry_elapsed_s")}
        if not stop_res.get("all_ok"):
            run_all_workers(ssh_bin, entry, key_file, workers, RESTART_TRAIN_SCRIPT, timeout=90, worker_timeout=60, out_limit=800)
            return fail({"stage": "stop_train_failed"})

    mode_results = {}
    restart_res = None
    port_map = {"v0": 29910, "v5": 29920, "v0_crosspod": 29930, "v5_crosspod": 29940}
    try:
        for idx, mode in enumerate(run_modes):
            port = port_map.get(mode, 29950 + idx * 10)
            script = make_pr43_script(mode, repo_dir, out_root, master_addr, port, job_id, warmups, iters)
            bres = run_all_workers(ssh_bin, entry, key_file, workers, script, timeout=540, worker_timeout=510, out_limit=10000)
            rec = {
                "ok": bool(bres and bres.get("all_ok")),
                "elapsed_s": bres.get("entry_elapsed_s") if bres else None,
            }
            if rec["ok"]:
                for w in bres.get("workers", []):
                    if w["node_rank"] == 0:
                        rec["rank0_stdout"] = w.get("stdout", "")[-4000:]
            else:
                rec["fail_workers"] = [
                    {"name": w["name"], "rc": w["rc"], "out": w.get("stdout", "")[-700:], "err": w.get("stderr", "")[-400:]}
                    for w in (bres.get("workers", []) if bres else []) if not w.get("ok")
                ]
            mode_results[mode] = rec
    finally:
        restart_res = run_all_workers(ssh_bin, entry, key_file, workers, RESTART_TRAIN_SCRIPT, timeout=90, worker_timeout=60, out_limit=800)

    # Analyze & pull traces for each passing mode (and re-analyze any prior mode in analyze_modes)
    for mode in analyze_modes:
        if mode not in mode_results:
            mode_results[mode] = {"ok": True, "reused_prior_run": True}
        if mode_results[mode]["ok"]:
            analysis = analyze_pr43_on_worker0(ssh_bin, entry, key_file, out_root, mode)
            mode_results[mode]["analysis"] = analysis
            if analysis.get("ok") and mode in run_modes:
                mode_results[mode]["profile_pull"] = pull_selected_traces(
                    ssh_bin, entry, key_file, out_root, mode, int(analysis["slowest_rank"]), local_folder
                )

    out = {
        "ok": all(mode_results[m]["ok"] for m in run_modes),
        "commit": "409f609c672d16b368ea97001daa91b7e8c94012",
        "wait": {"polls": polls, "wait_elapsed_s": wait_elapsed},
        "stop_train": stop_info,
        "modes": mode_results,
        "train_restored": {
            "all_ok": bool(restart_res and restart_res.get("all_ok")),
            "workers": [
                {"name": w["name"], "ok": w["ok"], "out": w.get("stdout", "").strip().splitlines()[-1] if w.get("stdout", "").strip() else ""}
                for w in (restart_res.get("workers", []) if restart_res else [])
            ],
        },
    }
    text = json.dumps(out, ensure_ascii=False, indent=2)
    if len(text.encode("utf-8")) > 55000:
        text = json.dumps(out, ensure_ascii=False, separators=(",", ":"))
    sys.stdout.write(text + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
