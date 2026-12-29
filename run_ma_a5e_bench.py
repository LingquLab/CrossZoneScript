#!/usr/bin/env python3
"""Discover an idle NPU across all 16 workers of ModelArts job a9d147ce, build on worker-0, and run HBM/L2 suite."""

from __future__ import annotations

import io
import json
import pathlib
import re
import subprocess
import sys
import tarfile

REPO_ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(REPO_ROOT / "ma"))
import modelarts_workers as ma  # noqa: E402

JOB_TEXT = r"""
作业ID
a9d147ce-9c23-4b7c-b9de-6c8f9058cc22
密钥对public_huabei3_fp8
ssh://root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com:31634
工作目录
/home/ma-user/modelarts/user-job-dir
实例数
16
worker-0: 12.16.30.254
worker-1: 12.16.32.244
worker-2: 12.16.35.252
worker-3: 12.16.47.4
worker-4: 12.16.12.94
worker-5: 12.16.50.86
worker-6: 12.16.61.210
worker-7: 12.16.62.207
worker-8: 12.16.4.96
worker-9: 12.16.4.216
worker-10: 12.16.46.162
worker-11: 12.16.55.211
worker-12: 12.16.29.193
worker-13: 12.16.19.194
worker-14: 12.16.21.62
worker-15: 12.16.21.155
"""

STEPS = "0,0t,0w,0d,0q,0y,0z"
TRIALS = 7
WIN_USER = "admin"
JOB_TAG = "a9d147ce"

PROBE_IDLE_CMD = r"""python3 - <<'PY'
import glob, json, os, re, subprocess

out = ""
rc = 0
try:
    out = subprocess.check_output(["npu-smi", "info"], text=True, stderr=subprocess.STDOUT, timeout=15)
except Exception as exc:
    rc = 1
    out = str(exc)

npus = sorted(int(re.search(r"davinci(\d+)$", p).group(1)) for p in glob.glob("/dev/davinci[0-9]*") if re.search(r"davinci(\d+)$", p))
if not npus:
    npus = list(range(8))

busy = {i: [] for i in npus}
pat = re.compile(r"^\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*([^|]+?)\s*\|\s*(\d+)\s*\|")
for line in out.splitlines():
    m = pat.match(line.strip())
    if m:
        nid = int(m.group(1))
        if nid in busy:
            busy[nid].append({"pid": int(m.group(2)), "name": m.group(3).strip(), "mem_mb": int(m.group(4))})

idle = [i for i in npus if not busy[i]]
ps_out = ""
try:
    ps_out = subprocess.check_output("ps -eo pid,cmd | grep -E 'perf_v6|train\\.py' | grep -v grep | head -n 6", shell=True, text=True, timeout=5)
except Exception:
    pass

print("__IDLE__" + json.dumps({
    "host": os.uname().nodename,
    "rc": rc,
    "npus": npus,
    "idle": idle,
    "busy_cnt": {str(k): len(v) for k, v in busy.items() if v},
    "sample_procs": [v[0]["name"] for v in busy.values() if v][:4],
    "ps_head": [ln.strip()[:120] for ln in ps_out.splitlines() if ln.strip()][:4],
}, ensure_ascii=False))
PY
"""


def clean(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)


def make_tar_bytes(repo_root: pathlib.Path) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for rel_dir in ("ascend_a5_mem_microbench", "deep_gemm_inc"):
            base = repo_root / rel_dir
            for p in sorted(base.rglob("*")):
                if p.is_file() and "results" not in p.parts and "__pycache__" not in p.parts:
                    arc = p.relative_to(repo_root).as_posix()
                    data = p.read_bytes()
                    if p.suffix in (".sh", ".py", ".hpp", ".cpp", ".asc", ".md"):
                        data = data.replace(b"\r\n", b"\n")
                    ti = tarfile.TarInfo(name=arc)
                    ti.size = len(data)
                    ti.mode = 0o755 if p.suffix in (".sh", ".py") else 0o644
                    tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def main() -> int:
    parsed = ma.parse_job_text(JOB_TEXT)
    extra_dirs = [
        pathlib.Path.home() / ".ssh",
        pathlib.Path.home() / "AppData" / "Local" / "CrossZone" / "credentials",
        pathlib.Path.home(),
    ]
    key_file = ma.find_private_key(parsed["key_pair"], extra_dirs)
    if key_file is None:
        print("KEY_NOT_FOUND", file=sys.stderr)
        return 2

    all_workers = [f"worker-{i}" for i in range(16)]
    probe_res = ma.run_remote(
        parsed=parsed,
        key_file=key_file,
        port_range=(30000, 30200),
        fallback_end=31000,
        exec_cmd=PROBE_IDLE_CMD,
        selected_workers=all_workers,
        timeout=90,
    )

    worker_states = []
    chosen = None
    for w in probe_res.get("workers", []):
        wname = w.get("name")
        st = {"worker": wname, "ok": w.get("ok"), "idle": [], "sample_procs": [], "ps_head": []}
        so = w.get("stdout") or ""
        idx = so.find("__IDLE__")
        if idx >= 0:
            try:
                info = json.loads(so[idx + 8:].splitlines()[0])
                st["idle"] = info.get("idle", [])
                st["busy_cnt"] = info.get("busy_cnt", {})
                st["sample_procs"] = info.get("sample_procs", [])
                st["ps_head"] = info.get("ps_head", [])
                if chosen is None and st["idle"]:
                    chosen = (wname, st["idle"][0])
            except Exception as exc:
                st["parse_err"] = str(exc)
        else:
            st["err"] = (w.get("error") or w.get("stderr") or "")[-180:]
        worker_states.append(st)

    # Always upload & build on worker-0 CPU (zero NPU impact) and stage to NFS
    entry_ssh = [
        "ssh", "-T",
        "-i", str(key_file),
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=15",
        "-o", "StrictHostKeyChecking=no",
        "-p", str(parsed["entry"]["port"]),
        f"{parsed['entry']['user']}@{parsed['entry']['host']}",
    ]

    build_src = f"/tmp/tilexr/{WIN_USER}/ma-job-{JOB_TAG}/src"
    nfs_bin_dir = f"/mnt/sfsturbo/tilexr/workspaces/{WIN_USER}/repos/a5_mem_bench_{JOB_TAG}"
    nfs_run_dir = f"/mnt/sfsturbo/tilexr/workspaces/{WIN_USER}/runs/a5_mem_bench_{JOB_TAG}"

    if chosen is None:
        out = {
            "status": "NO_IDLE_NPU_FOUND",
            "workers_checked": len(worker_states),
            "worker_states": worker_states,
        }
        print(clean(json.dumps(out, ensure_ascii=False, indent=2)))
        return 0

    target_worker, target_dev = chosen
    tar_bytes = make_tar_bytes(REPO_ROOT)
    r_up = subprocess.run(
        entry_ssh + [f"rm -rf '{build_src}' && mkdir -p '{build_src}' && tar -xzf - -C '{build_src}' && echo UPLOAD_OK"],
        input=tar_bytes, capture_output=True, timeout=90,
    )
    up_so = clean(r_up.stdout.decode("utf-8", "ignore"))
    up_se = clean(r_up.stderr.decode("utf-8", "ignore"))
    if r_up.returncode != 0 or "UPLOAD_OK" not in up_so:
        print(f"UPLOAD_FAILED rc={r_up.returncode}\n{up_se[-1200:]}\n{up_so[-800:]}", file=sys.stderr)
        return 3

    build_cmd = f"""set -euo pipefail
echo "=== BEGIN_BUILD ==="
if [ -f /usr/local/Ascend/cann-9.2.2/set_env.sh ]; then
    source /usr/local/Ascend/cann-9.2.2/set_env.sh
elif [ -f /usr/local/Ascend/cann/set_env.sh ]; then
    source /usr/local/Ascend/cann/set_env.sh
else
    source /usr/local/Ascend/ascend-toolkit/set_env.sh
fi
cd '{build_src}/ascend_a5_mem_microbench'
chmod +x build.sh run_suite.py run_full_all.sh
./build.sh '{build_src}/build' '{build_src}/deep_gemm_inc'
mkdir -p '{nfs_bin_dir}' '{nfs_run_dir}'
for f in mem_microbench.o mem_microbench_host; do
    cp -f '{build_src}/build/'$f '{nfs_bin_dir}/'$f'.tmp'
    mv -f '{nfs_bin_dir}/'$f'.tmp' '{nfs_bin_dir}/'$f
done
for f in run_suite.py run_full_all.sh; do
    cp -f '{build_src}/ascend_a5_mem_microbench/'$f '{nfs_bin_dir}/'$f'.tmp'
    mv -f '{nfs_bin_dir}/'$f'.tmp' '{nfs_bin_dir}/'$f
done
chmod +x '{nfs_bin_dir}/mem_microbench_host' '{nfs_bin_dir}/run_suite.py' '{nfs_bin_dir}/run_full_all.sh'
echo "=== BUILD_AND_STAGE_OK ==="
"""
    r_bld = subprocess.run(entry_ssh + ["bash -s"], input=build_cmd.encode("utf-8"), capture_output=True, timeout=180)
    bld_so = clean(r_bld.stdout.decode("utf-8", "ignore"))
    bld_se = clean(r_bld.stderr.decode("utf-8", "ignore"))
    if r_bld.returncode != 0 or "=== BUILD_AND_STAGE_OK ===" not in bld_so:
        print(f"BUILD_FAILED rc={r_bld.returncode}\n{bld_se[-1500:]}\n{bld_so[-1500:]}", file=sys.stderr)
        return 4

    local_run_dir = f"/tmp/tilexr/{WIN_USER}/ma-job-{JOB_TAG}/run"
    run_cmd = f"""set -euo pipefail
echo "=== BEGIN_BENCH ==="
ls '{nfs_bin_dir}' >/dev/null
rm -rf '{local_run_dir}'
mkdir -p '{local_run_dir}'
cp -f '{nfs_bin_dir}/mem_microbench.o' '{nfs_bin_dir}/mem_microbench_host' '{nfs_bin_dir}/run_suite.py' '{nfs_bin_dir}/run_full_all.sh' '{local_run_dir}/'
chmod +x '{local_run_dir}/mem_microbench_host' '{local_run_dir}/run_suite.py' '{local_run_dir}/run_full_all.sh'
if [ -f /usr/local/Ascend/cann-9.2.2/set_env.sh ]; then
    source /usr/local/Ascend/cann-9.2.2/set_env.sh
elif [ -f /usr/local/Ascend/cann/set_env.sh ]; then
    source /usr/local/Ascend/cann/set_env.sh
else
    source /usr/local/Ascend/ascend-toolkit/set_env.sh
fi
cd '{local_run_dir}'
./run_full_all.sh --tag ma_a5e --device {target_dev} --trials {TRIALS} --skip-build --build-dir '{local_run_dir}' --steps '{STEPS}'
OUT_DIR=$(ls -dt results/ma_a5e_* | head -n 1)
cp -f "$OUT_DIR/full_all.csv" "$OUT_DIR/full_all.md" "$OUT_DIR/env_meta.txt" '{nfs_run_dir}/' 2>/dev/null || true
echo "=== TARGET={target_worker}:NPU{target_dev} ==="
echo "=== BOARD_MEM ==="
npu-smi info -t board -i {target_dev} 2>&1 | grep -E 'Chip Name|Chip Version|NPU Name|Product Name|Firmware|Software' || true
npu-smi info -t memory -i {target_dev} 2>&1 | grep -E 'HBM|DDR' || true
echo "=== CSV_BEGIN ==="
cat "$OUT_DIR/full_all.csv"
echo "=== CSV_END ==="
"""

    run_res = ma.run_remote(
        parsed=parsed,
        key_file=key_file,
        port_range=(30000, 30200),
        fallback_end=31000,
        exec_cmd=run_cmd,
        selected_workers=[target_worker],
        timeout=420,
    )

    w0 = (run_res.get("workers") or [{}])[0]
    r_so = clean(w0.get("stdout") or "")
    r_se = clean(w0.get("stderr") or "")
    idx = r_so.find("=== TARGET=")
    if not w0.get("ok") or idx < 0:
        print(f"BENCH_FAILED worker={target_worker} dev={target_dev} ec={w0.get('exit_code')}\nERR={w0.get('error')}\nSTDERR={r_se[-1200:]}\nSTDOUT={r_so[-2000:]}", file=sys.stderr)
        return 5

    # Save full output locally in green dir
    out_dir = pathlib.Path.cwd() / "ma_a5e_out"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "stdout.txt").write_text(r_so, encoding="utf-8")

    body = r_so[idx:]
    idle_summary = [f"{s['worker']}:idle={s['idle']}" for s in worker_states if s.get("idle")]
    prefix = f"CHOSEN={target_worker}:NPU{target_dev} | IDLE_WORKERS={idle_summary[:6]}\n"
    full_out = prefix + body
    if len(full_out.encode("utf-8")) > 52000:
        full_out = full_out.encode("utf-8")[:51000].decode("utf-8", "ignore") + "\n...[truncated]..."
    print(full_out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
