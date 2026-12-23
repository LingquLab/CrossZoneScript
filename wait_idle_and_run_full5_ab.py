#!/usr/bin/env python3
"""Multi-variant A/B 64P BS1024 full5 runner on ModelArts cluster:
1. Poll D:\\4_脚本工具\\check_npu_idle.py every N seconds until all 64 NPUs have no external workload.
2. Stop train.py placeholders across 8 workers ONCE.
3. Run each variant back-to-back (Cold-L2+Verify, Warm-L2, 5-Pool 96-Core Profiler Cold-L2)
   in its own all-workers call so one failure does not block the other variant.
4. Always restore train.py placeholders in finally.
5. Pull profiling artifacts for every passing variant to green PC Downloads (untruncated SSH).
"""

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
                    timeout: int, worker_timeout: int, out_limit: int = 14000) -> dict:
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
npu-smi info | grep -A 12 'Process id' | head -n 14 || true
test "$IDLE" -eq 8
'''


def make_bench_script(tag: str, repo_dir: str, build_subdir: str, prof_remote_dir: str,
                      master_addr: str, domain_base: int, job_id: str, run_root: str) -> str:
    d1, d2, d3 = domain_base, domain_base + 1, domain_base + 2
    return f'''set -euo pipefail
IDLE_LINES=$(npu-smi info | grep -c 'No running processes found in NPU' || true)
if [ "$IDLE_LINES" -ne 8 ]; then
  echo "NOT_IDLE worker=$MA_WORKER_NAME idle=$IDLE_LINES"
  npu-smi info | grep -A 12 'Process id' | head -n 14 || true
  exit 2
fi
REPO={repo_dir}
BUILD_DIR="$REPO/{build_subdir}"
LOCAL_ROOT=/tmp/tilexr/hapi-hzy/ma-job-{job_id}
RUN_ROOT={run_root}
ARCHIVE_DIR="$RUN_ROOT/nodes/worker-${{MA_NODE_RANK}}/logs_{tag}"
PROF_DIR={prof_remote_dir}
mkdir -p "$LOCAL_ROOT/pycache" "$LOCAL_ROOT/jit_cache" "$LOCAL_ROOT/plog_{tag}" \\
  "$LOCAL_ROOT/runtime_logs/{tag}_cold" "$LOCAL_ROOT/runtime_logs/{tag}_warm" "$LOCAL_ROOT/runtime_logs/{tag}_prof" \\
  "$ARCHIVE_DIR" "$PROF_DIR"
export PYTHONPYCACHEPREFIX="$LOCAL_ROOT/pycache"
export ASCEND_CACHE_PATH="$LOCAL_ROOT/jit_cache"
export ASCEND_PROCESS_LOG_PATH="$LOCAL_ROOT/plog_{tag}"
set +u
source /usr/local/Ascend/cann-9.2.2/set_env.sh
set -u
ls "$BUILD_DIR" >/dev/null
cd "$REPO"

# Run 1: Plain Cold-L2 + 2-Epoch Verify
python3 tests/megamoe_pooled/run_full5_distributed.py \\
  --nnodes 8 --node-rank "$MA_NODE_RANK" --local-ranks 8 \\
  --master-addr {master_addr} --master-port 29700 --domain {d1} \\
  --build-dir "$BUILD_DIR" --log-dir "$LOCAL_ROOT/runtime_logs/{tag}_cold" \\
  --tokens 1024 --local-experts 6 --topk 6 --shared 1 \\
  --verify 1 --warmup 5 --iterations 25 --clock-align 1 --cold-l2 1 --timeout 240 >/tmp/{tag}_cold_n${{MA_NODE_RANK}}.out

# Run 2: Plain Warm-L2
python3 tests/megamoe_pooled/run_full5_distributed.py \\
  --nnodes 8 --node-rank "$MA_NODE_RANK" --local-ranks 8 \\
  --master-addr {master_addr} --master-port 29700 --domain {d2} \\
  --build-dir "$BUILD_DIR" --log-dir "$LOCAL_ROOT/runtime_logs/{tag}_warm" \\
  --tokens 1024 --local-experts 6 --topk 6 --shared 1 \\
  --verify 0 --warmup 5 --iterations 25 --clock-align 1 --cold-l2 0 --timeout 180 >/tmp/{tag}_warm_n${{MA_NODE_RANK}}.out

# Run 3: 5-Pool 96-Core Profiler Cold-L2
python3 tests/megamoe_pooled/run_full5_distributed.py \\
  --nnodes 8 --node-rank "$MA_NODE_RANK" --local-ranks 8 \\
  --master-addr {master_addr} --master-port 29700 --domain {d3} \\
  --build-dir "$BUILD_DIR" --log-dir "$LOCAL_ROOT/runtime_logs/{tag}_prof" \\
  --tokens 1024 --local-experts 6 --topk 6 --shared 1 \\
  --verify 0 --warmup 5 --iterations 25 --clock-align 1 --cold-l2 1 --profile 1 --profile-dir "$PROF_DIR" --timeout 180 >/tmp/{tag}_prof_n${{MA_NODE_RANK}}.out

D_COLD=$(ls -1dt "$LOCAL_ROOT/runtime_logs/{tag}_cold"/full5-node${{MA_NODE_RANK}}-* | head -n 1)
cp -r "$D_COLD" "$ARCHIVE_DIR/" 2>/dev/null || true

if [ "$MA_NODE_RANK" -eq 0 ]; then
  echo '=== RUN 1: COLD-L2 PLAIN + VERIFY ==='
  grep -E '^(\\[TILEXR-PORTS\\]|FULL5_CONFIG|FULL5_VERIFY|FULL5_BENCH_SUMMARY|POOLED_FULL5_)' "$D_COLD/rank_0.log" || true
  echo '=== RUN 2: WARM-L2 PLAIN ==='
  D_WARM=$(ls -1dt "$LOCAL_ROOT/runtime_logs/{tag}_warm"/full5-node0-* | head -n 1)
  grep -E '^(FULL5_CONFIG|FULL5_BENCH_SUMMARY|POOLED_FULL5_)' "$D_WARM/rank_0.log" || true
  echo '=== RUN 3: 5-POOL 96-CORE PROFILER (COLD-L2) ==='
  D_PROF=$(ls -1dt "$LOCAL_ROOT/runtime_logs/{tag}_prof"/full5-node0-* | head -n 1)
  sed -n '/FULL5_BENCH_SUMMARY/,$p' "$D_PROF/rank_0.log" | head -n 140
  ls -lh "$PROF_DIR"
else
  echo "NODE_${{MA_NODE_RANK}}_ALL3_PASS"
fi
'''


def make_restart_train_script(train_dir: str = "", train_duration: str = "43200") -> str:
    tdir = train_dir or "/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z"
    return f'''set -euo pipefail
DIR={tdir}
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
    nohup "$PY" "$DIR/train.py" "$d" {train_duration} </dev/null >>"$DIR/rank${{d}}.log" 2>&1 &
  done
  sleep 8
fi
PROC_CNT=$(pgrep -fc '[s]ynthetic-training-20261221T022447Z/train.py' || true)
NPU_CNT=$(npu-smi info | grep -c 'python3' || true)
echo "WORKER=$MA_WORKER_NAME TRAIN_PROCS=$PROC_CNT NPU_ACTIVE=$NPU_CNT"
test "$PROC_CNT" -eq 8
test "$NPU_CNT" -ge 8
'''


def pull_profile_untruncated(ssh_bin: str, entry: dict, key_file: Path,
                             prof_remote_dir: str, local_profile_name: str) -> dict:
    remote_py = (
        "import base64,hashlib,io,json,os,tarfile\n"
        f"d={prof_remote_dir!r}\n"
        "files=sorted(f for f in os.listdir(d) if os.path.isfile(os.path.join(d,f)))\n"
        "shas={f:hashlib.sha256(open(os.path.join(d,f),'rb').read()).hexdigest() for f in files}\n"
        "buf=io.BytesIO()\n"
        "tf=tarfile.open(fileobj=buf,mode='w:gz')\n"
        "for f in files:\n"
        "    tf.add(os.path.join(d,f),arcname=f)\n"
        "tf.close()\n"
        "print('__PULL_JSON__'+json.dumps({'shas':shas,'b64':base64.b64encode(buf.getvalue()).decode('ascii')}))\n"
    )
    b64_py = base64.b64encode(remote_py.encode("utf-8")).decode("ascii")
    remote_cmd = f"python3 -c \"import base64; exec(base64.b64decode('{b64_py}').decode('utf-8'))\""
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
    dest_dir = Path.home() / "Downloads" / local_profile_name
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
    return {
        "ok": True,
        "remote_dir": prof_remote_dir,
        "local_dir": str(dest_dir),
        "compressed_bytes": len(raw_tar),
        "files": verified,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))

    variants = args["variants"]
    max_wait_s = int(args.get("max_wait_seconds", 900))
    poll_interval_s = int(args.get("poll_interval_seconds", 5))
    stable_required = int(args.get("stable_polls", 2))

    cfg = json.loads(WORKER_INFO_PATH.read_text(encoding="utf-8-sig"))
    job_id = args.get("job_id") or cfg["job_id"]
    run_root = args.get("run_root") or f"/mnt/sfsturbo/tilexr/workspaces/hapi-hzy/runs/ma-job-{job_id}"
    train_dir = args.get("train_dir", "")
    train_duration = str(args.get("train_duration", "43200"))
    restart_train_script = make_restart_train_script(train_dir, train_duration)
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
    t_wait_start = time.monotonic()
    polls = 0
    consecutive_ready = 0
    last_ext_busy = {}
    last_strict_idle = 0
    last_ready_npus = 0
    last_total_npus = 0

    while True:
        polls += 1
        snap = poll_once(poll_cfg_path, timeout=45)
        all_ready, ready_npus, total_npus, ext_busy = analyze_poll(snap)
        last_ext_busy = ext_busy
        last_strict_idle = int(snap.get("idle_npus", 0)) if snap.get("ok") else 0
        last_ready_npus = ready_npus
        last_total_npus = total_npus

        if all_ready:
            consecutive_ready += 1
            if consecutive_ready >= stable_required:
                break
        else:
            consecutive_ready = 0

        elapsed = time.monotonic() - t_wait_start
        if elapsed >= max_wait_s:
            return fail({
                "stage": "wait_idle_timeout",
                "polls": polls,
                "wait_elapsed_s": round(elapsed, 1),
                "strict_idle": f"{last_strict_idle}/{last_total_npus}",
                "ready_without_external": f"{last_ready_npus}/{last_total_npus}",
                "external_busy": last_ext_busy,
            })
        time.sleep(poll_interval_s)

    wait_elapsed = round(time.monotonic() - t_wait_start, 2)

    # Phase 2: stop train.py placeholders once
    stop_info = {"skipped": True}
    if last_strict_idle < 64:
        stop_res = run_all_workers(
            ssh_bin, entry, key_file, workers, STOP_TRAIN_SCRIPT,
            timeout=90, worker_timeout=60, out_limit=1200,
        )
        stop_info = {"all_ok": stop_res.get("all_ok"), "elapsed_s": stop_res.get("entry_elapsed_s")}
        if not stop_res.get("all_ok"):
            run_all_workers(
                ssh_bin, entry, key_file, workers, restart_train_script,
                timeout=90, worker_timeout=60, out_limit=800,
            )
            return fail({
                "stage": "stop_train_failed",
                "wait_elapsed_s": wait_elapsed,
                "polls": polls,
                "workers": [
                    {"name": w["name"], "ok": w["ok"], "rc": w["rc"], "out": w.get("stdout", "")[-160:]}
                    for w in stop_res.get("workers", [])
                ],
            })

    # Phase 3: run every variant back-to-back, ALWAYS restoring train.py in finally
    variant_results = []
    restart_res = None
    try:
        for idx, v in enumerate(variants):
            tag = v["tag"]
            domain_base = int(v.get("domain_base", 20 + idx * 10))
            script = make_bench_script(
                tag=tag,
                repo_dir=v["repo_dir"],
                build_subdir=v["build_subdir"],
                prof_remote_dir=v["prof_remote_dir"],
                master_addr=master_addr,
                domain_base=domain_base,
                job_id=job_id,
                run_root=run_root,
            )
            bres = run_all_workers(
                ssh_bin, entry, key_file, workers, script,
                timeout=390, worker_timeout=360, out_limit=15000,
            )
            item = {
                "tag": tag,
                "branch": v.get("branch", ""),
                "commit": v.get("commit", ""),
                "ok": bool(bres and bres.get("all_ok")),
                "elapsed_s": bres.get("entry_elapsed_s") if bres else None,
            }
            if item["ok"]:
                w0_out = ""
                peers = []
                for w in bres.get("workers", []):
                    if w["node_rank"] == 0:
                        w0_out = w.get("stdout", "")
                    else:
                        peers.append({"name": w["name"], "ok": w["ok"], "out": w.get("stdout", "").strip()})
                item["rank0_output"] = w0_out
                item["peer_status"] = peers
            else:
                item["workers_fail"] = [
                    {
                        "name": w["name"], "ok": w["ok"], "rc": w["rc"],
                        "out": w.get("stdout", "")[-350:], "err": w.get("stderr", "")[-350:],
                    }
                    for w in (bres.get("workers", []) if bres else [])
                ]
            variant_results.append(item)
    finally:
        restart_res = run_all_workers(
            ssh_bin, entry, key_file, workers, restart_train_script,
            timeout=90, worker_timeout=60, out_limit=800,
        )

    # Phase 4: pull profiling for all passing variants
    for v, item in zip(variants, variant_results):
        if item["ok"]:
            item["profile_pull"] = pull_profile_untruncated(
                ssh_bin, entry, key_file, v["prof_remote_dir"], v["local_profile_name"]
            )

    all_passed = all(x["ok"] for x in variant_results)
    out_payload = {
        "ok": all_passed,
        "wait": {"polls": polls, "wait_elapsed_s": wait_elapsed, "stable_polls": stable_required},
        "stop_train": stop_info,
        "variants": variant_results,
        "train_restored": {
            "all_ok": bool(restart_res and restart_res.get("all_ok")),
            "workers": [
                {"name": w["name"], "ok": w["ok"], "out": w.get("stdout", "").strip().splitlines()[-1] if w.get("stdout", "").strip() else ""}
                for w in (restart_res.get("workers", []) if restart_res else [])
            ],
        },
    }
    text = json.dumps(out_payload, ensure_ascii=False, indent=2)
    if len(text.encode("utf-8")) > 55000:
        text = json.dumps(out_payload, ensure_ascii=False, separators=(",", ":"))
    sys.stdout.write(text + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
