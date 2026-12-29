#!/usr/bin/env python3
"""Run Step 0r (HBM R:W ratio, BIU scaling, AIC+AIV 2+1 mix) on an idle NPU of ModelArts job c5a942b9."""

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
c5a942b9-51d9-4017-8118-46559b32e007
密钥对public_huabei3_fp8
ssh://root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com:31116
工作目录
/home/ma-user/modelarts/user-job-dir
实例数
8
worker-0: 12.16.30.254
worker-1: 12.16.12.94
worker-2: 12.16.50.86
worker-3: 12.16.35.252
worker-4: 12.16.29.193
worker-5: 12.16.19.194
worker-6: 12.16.21.62
worker-7: 12.16.21.155
"""

TRIALS = 5
WIN_USER = "admin"
JOB_TAG = "c5a942b9"

PROBE_IDLE_CMD = (
    "python3 -c '"
    "import glob, json, os, re, subprocess; "
    "out = subprocess.check_output([\"npu-smi\", \"info\"], text=True, stderr=subprocess.STDOUT, timeout=15); "
    "npus = sorted(int(re.search(r\"davinci(\\d+)$\", p).group(1)) for p in glob.glob(\"/dev/davinci[0-9]*\") if re.search(r\"davinci(\\d+)$\", p)) or list(range(8)); "
    "busy = {i: [] for i in npus}; "
    "pat = re.compile(r\"^\\|\\s*(\\d+)\\s*\\|\\s*(\\d+)\\s*\\|\\s*([^|]+?)\\s*\\|\\s*(\\d+)\\s*\\|\"); "
    "[busy[int(m.group(1))].append(m.group(3).strip()) for ln in out.splitlines() if (m := pat.match(ln.strip())) and int(m.group(1)) in busy]; "
    "idle = [i for i in npus if not busy[i]]; "
    "print(\"__IDLE__\" + json.dumps({\"host\": os.uname().nodename, \"idle\": idle, \"busy\": {str(k): v for k, v in busy.items() if v}}))"
    "'"
)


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

    all_workers = [f"worker-{i}" for i in range(8)]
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
        st = {"worker": wname, "ok": w.get("ok"), "idle": [], "busy": {}}
        so = w.get("stdout") or ""
        idx = so.find("__IDLE__")
        if idx >= 0:
            try:
                info = json.loads(so[idx + 8:].splitlines()[0])
                st["idle"] = info.get("idle", [])
                st["busy"] = info.get("busy", {})
                if chosen is None and st["idle"]:
                    chosen = (wname, st["idle"][0])
            except Exception as exc:
                st["parse_err"] = str(exc)
        else:
            st["err"] = (w.get("error") or w.get("stderr") or "")[-180:]
        worker_states.append(st)

    if chosen is None:
        print(clean(json.dumps({"status": "NO_IDLE_NPU_FOUND", "worker_states": worker_states}, ensure_ascii=False, indent=2)))
        return 0

    target_worker, target_dev = chosen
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
    local_run_dir = f"/tmp/tilexr/{WIN_USER}/ma-job-{JOB_TAG}/run"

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

    build_cmd = rf"""set -euo pipefail
echo "=== BEGIN_BUILD ==="
if [ -f /usr/local/Ascend/cann-9.2.2/set_env.sh ]; then
    source /usr/local/Ascend/cann-9.2.2/set_env.sh
elif [ -f /usr/local/Ascend/cann/set_env.sh ]; then
    source /usr/local/Ascend/cann/set_env.sh
else
    source /usr/local/Ascend/ascend-toolkit/set_env.sh
fi
cd '{build_src}/ascend_a5_mem_microbench'
chmod +x build.sh
./build.sh '{build_src}/build' '{build_src}/deep_gemm_inc'
mkdir -p '{nfs_bin_dir}' '{nfs_run_dir}'
for f in mem_microbench.o mem_microbench_host; do
    cp -f '{build_src}/build/'$f '{nfs_bin_dir}/'$f'.tmp'
    mv -f '{nfs_bin_dir}/'$f'.tmp' '{nfs_bin_dir}/'$f
done
cat > '{nfs_bin_dir}/run_step0r.sh.tmp' <<'RUNSH'
#!/usr/bin/env bash
set -euo pipefail
PREF_DEV="${{1:-0}}"
TRIALS="${{2:-5}}"
NFS_BIN="{nfs_bin_dir}"
NFS_RUN="{nfs_run_dir}"
LOCAL_RUN="{local_run_dir}"

ls "$NFS_BIN" >/dev/null
rm -rf "$LOCAL_RUN"
mkdir -p "$LOCAL_RUN"
cp -f "$NFS_BIN/mem_microbench.o" "$NFS_BIN/mem_microbench_host" "$LOCAL_RUN/"
chmod +x "$LOCAL_RUN/mem_microbench_host"

if [ -f /usr/local/Ascend/cann-9.2.2/set_env.sh ]; then
    source /usr/local/Ascend/cann-9.2.2/set_env.sh
elif [ -f /usr/local/Ascend/cann/set_env.sh ]; then
    source /usr/local/Ascend/cann/set_env.sh
else
    source /usr/local/Ascend/ascend-toolkit/set_env.sh
fi

DEV=$(python3 - "$PREF_DEV" <<'PY'
import glob, re, subprocess, sys
pref = int(sys.argv[1])
out = subprocess.check_output(["npu-smi", "info"], text=True, stderr=subprocess.STDOUT, timeout=15)
npus = sorted(int(re.search(r"davinci(\d+)$", p).group(1)) for p in glob.glob("/dev/davinci[0-9]*") if re.search(r"davinci(\d+)$", p)) or list(range(8))
busy = set()
pat = re.compile(r"^\|\s*(\d+)\s*\|\s*(\d+)\s*\|\s*([^|]+?)\s*\|\s*(\d+)\s*\|")
for ln in out.splitlines():
    m = pat.match(ln.strip())
    if m:
        busy.add(int(m.group(1)))
idle = [i for i in npus if i not in busy]
if pref in idle:
    print(pref)
elif idle:
    print(idle[0])
else:
    print(-1)
PY
)
if [ "$DEV" = "-1" ]; then
    echo "NO_IDLE_DEV_ON_TARGET" >&2
    exit 11
fi
echo "=== HOST=$(hostname) DEV=$DEV ==="
npu-smi info -t board -i "$DEV" 2>&1 | grep -E 'Chip Name|Chip Version|Product Name|Firmware|Software' || true
npu-smi info -t memory -i "$DEV" 2>&1 | grep -E 'HBM Capacity|HBM Clock' || true
cd "$LOCAL_RUN"
./mem_microbench_host ./mem_microbench.o "$DEV" --step 0r --trials "$TRIALS" > step0r.csv
cp -f step0r.csv "$NFS_RUN/step0r.csv"
echo "=== CSV_BEGIN ==="
cat step0r.csv
echo "=== CSV_END ==="
RUNSH
mv -f '{nfs_bin_dir}/run_step0r.sh.tmp' '{nfs_bin_dir}/run_step0r.sh'
chmod +x '{nfs_bin_dir}/mem_microbench_host' '{nfs_bin_dir}/run_step0r.sh'
echo "=== BUILD_AND_STAGE_OK ==="
"""
    r_bld = subprocess.run(entry_ssh + ["bash -s"], input=build_cmd.encode("utf-8"), capture_output=True, timeout=180)
    bld_so = clean(r_bld.stdout.decode("utf-8", "ignore"))
    bld_se = clean(r_bld.stderr.decode("utf-8", "ignore"))
    if r_bld.returncode != 0 or "=== BUILD_AND_STAGE_OK ===" not in bld_so:
        print(f"BUILD_FAILED rc={r_bld.returncode}\n{bld_se[-2000:]}\n{bld_so[-2000:]}", file=sys.stderr)
        return 4

    run_res = ma.run_remote(
        parsed=parsed,
        key_file=key_file,
        port_range=(30000, 30200),
        fallback_end=31000,
        exec_cmd=f"bash '{nfs_bin_dir}/run_step0r.sh' {target_dev} {TRIALS}",
        selected_workers=[target_worker],
        timeout=240,
    )
    w0 = (run_res.get("workers") or [{}])[0]
    so = clean(w0.get("stdout") or "")
    se = clean(w0.get("stderr") or "")
    if not w0.get("ok") or "=== CSV_END ===" not in so:
        print(f"BENCH_FAILED worker={target_worker} dev={target_dev} ec={w0.get('exit_code')}\nERR={w0.get('error')}\nSTDERR={se[-1500:]}\nSTDOUT={so[-2000:]}", file=sys.stderr)
        return 5

    idx = so.find("=== HOST=")
    print(f"TARGET={target_worker}:NPU{target_dev}")
    print(f"IDLE_SUMMARY={json.dumps({w['worker']: w['idle'] for w in worker_states if w.get('idle')})}")
    print(so[idx:] if idx >= 0 else so[-40000:])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
