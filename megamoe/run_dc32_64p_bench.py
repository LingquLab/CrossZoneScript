#!/usr/bin/env python3
"""Phase 2 (v4) driver on green Windows:
1. Fetches updated dispatch.hpp at commit 9946f49 and updates it on worker-0 NFS.
2. Rebuilds full5_distributed.o / full5_distributed_profiled.o / full5_distributed_host on worker-0.
3. Streams remote_run_dc32_64p.py to worker-0 (monitor idle/train.py -> Run 1 bench -> Run 2 trace -> relaunch train.py).
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

GATEWAY_HOST = "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
GATEWAY_PORT = "31586"
GATEWAY_USER = "root"
KEY_NAME = "public_huabei3_fp8"
REPO_URL = "https://github.com/LingquLab/DeepGEMM-Ascend.git"
TARGET_COMMIT = "6f4114f7bf34fd18dfa928d715e1be979b090c6c"
TARGET_BRANCH = "codex/megamoe-pooled-dc32-fused"
REMOTE_REPO = "/mnt/sfsturbo/tilexr/workspaces/admin/repos/DeepGEMM-Ascend-dc32-fused"
REMOTE_TMP_BUILD = "/tmp/tilexr/admin/b9db057a-c06e-4853-860e-08173a9db68c/build_dc32"
REMOTE_FINAL_BUILD = REMOTE_REPO + "/.build/pooled_full5"
TILEXR_PREFIX = "/mnt/sfsturbo/tilexr/workspaces/admin/installs/tilexr-rx64p"


def clean_text(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", s)


def find_ssh_key() -> str:
    home = Path.home()
    candidates = []
    for base in [home / ".ssh", Path("C:/Users") / os.environ.get("USERNAME", "") / ".ssh"]:
        if not base.exists():
            continue
        for pat in [f"{KEY_NAME}", f"{KEY_NAME}.pem", f"{KEY_NAME}*.pem", f"*{KEY_NAME}*"]:
            for p in base.glob(pat):
                if p.is_file() and p.suffix != ".pub":
                    candidates.append(str(p))
    if not candidates:
        raise RuntimeError(f"SSH private key matching {KEY_NAME} not found")
    candidates.sort(key=lambda x: (not x.endswith(".pem"), len(x)))
    return candidates[0]


def ssh_cmd(key_path: str, remote_cmd: str) -> list:
    return [
        "ssh", "-i", key_path, "-p", GATEWAY_PORT,
        "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "LogLevel=ERROR",
        "-o", "ConnectTimeout=20", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=12",
        f"{GATEWAY_USER}@{GATEWAY_HOST}", remote_cmd,
    ]


def extract_marker(text: str, begin: str, end: str) -> str:
    i = text.find(begin)
    j = text.find(end, i + len(begin)) if i >= 0 else -1
    if i < 0 or j < 0:
        raise RuntimeError(f"markers not found: out={text[-1500:]}")
    return text[i + len(begin):j].strip()


def sync_and_rebuild_all(key_path: str) -> dict:
    t0 = time.time()
    with tempfile.TemporaryDirectory(prefix="dg_sync_") as tmpdir:
        repo = Path(tmpdir) / "repo"
        subprocess.run(
            ["git", "clone", "--quiet", "-c", "core.autocrlf=false", "--depth", "1",
             "--branch", TARGET_BRANCH, REPO_URL, str(repo)],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180,
        )
        sha = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
        if not sha.startswith(TARGET_COMMIT[:12]):
            subprocess.run(["git", "-C", str(repo), "fetch", "--quiet", "origin", TARGET_COMMIT],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
            subprocess.run(["git", "-C", str(repo), "checkout", "--quiet", TARGET_COMMIT],
                           check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
            sha = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
        if not sha.startswith(TARGET_COMMIT[:12]):
            raise RuntimeError(f"commit mismatch: got {sha}, expected {TARGET_COMMIT}")
        tar_bytes = subprocess.check_output(
            ["git", "-C", str(repo), "archive", "--format=tar.gz", "HEAD", "deep_gemm", "tests/megamoe_pooled"],
            timeout=120,
        )

    p_up = subprocess.run(
        ssh_cmd(
            key_path,
            f"bash --noprofile --norc -c \"mkdir -p '{REMOTE_REPO}' && tar -xzf - -C '{REMOTE_REPO}' && echo ===TAR_OK===\"",
        ),
        input=tar_bytes, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=180,
    )
    if p_up.returncode != 0 or b"===TAR_OK===" not in p_up.stdout:
        raise RuntimeError(f"tar upload failed rc={p_up.returncode} err={clean_text(p_up.stderr.decode('utf-8','replace'))[-800:]}")

    build_sh = f"""set -euo pipefail
source /usr/local/Ascend/cann/set_env.sh
cd '{REMOTE_REPO}'
export TILEXR_PREFIX='{TILEXR_PREFIX}'
export TILEXR_INCLUDE_DIR='{TILEXR_PREFIX}/include'
export TILEXR_LIBRARY_DIR='{TILEXR_PREFIX}/lib64'
rm -rf '{REMOTE_TMP_BUILD}'
mkdir -p '{REMOTE_TMP_BUILD}' '{REMOTE_FINAL_BUILD}'
bash --noprofile --norc tests/megamoe_pooled/run_full5_distributed.sh build '{REMOTE_TMP_BUILD}'
for f in full5_distributed.o full5_distributed_profiled.o full5_distributed_host; do
    cp -f "{REMOTE_TMP_BUILD}/$f" "{REMOTE_FINAL_BUILD}/$f.tmp.$$"
    mv -f "{REMOTE_FINAL_BUILD}/$f.tmp.$$" "{REMOTE_FINAL_BUILD}/$f"
done
echo "===BUILD_ALL_OK==="
"""
    p_b = subprocess.run(
        ssh_cmd(key_path, "bash --noprofile --norc -s"),
        input=build_sh.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=420,
    )
    if p_b.returncode != 0 or b"===BUILD_ALL_OK===" not in p_b.stdout:
        raise RuntimeError(
            f"rebuild failed rc={p_b.returncode} out={clean_text(p_b.stdout.decode('utf-8','replace'))[-1000:]} "
            f"err={clean_text(p_b.stderr.decode('utf-8','replace'))[-1000:]}"
        )
    return {"commit": sha, "tar_bytes": len(tar_bytes), "rebuild_elapsed_s": round(time.time() - t0, 1)}


def download_trace_files(key_path: str, trace_files: list, run_name: str) -> dict:
    import base64
    import hashlib
    dest_dir = Path.home() / "Downloads" / run_name
    dest_dir.mkdir(parents=True, exist_ok=True)
    saved = []
    for tf in trace_files:
        rpath = tf["path"]
        fn = os.path.basename(rpath)
        script = (
            f"set -euo pipefail\n"
            f"sha=$(sha256sum '{rpath}' | awk '{{print $1}}')\n"
            f"echo \"===SHA===$sha===END_SHA===\"\n"
            f"echo \"===B64===\"\n"
            f"base64 -w0 '{rpath}'\n"
            f"echo\n"
            f"echo \"===END_B64===\"\n"
        )
        p = subprocess.run(
            ssh_cmd(key_path, "bash --noprofile --norc -s"),
            input=script.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120,
        )
        if p.returncode != 0:
            raise RuntimeError(f"dl failed {fn} rc={p.returncode}")
        out = p.stdout.decode("utf-8", errors="replace")
        rsha = out.split("===SHA===", 1)[1].split("===END_SHA===", 1)[0].strip()
        raw = base64.b64decode(out.split("===B64===", 1)[1].split("===END_B64===", 1)[0].strip())
        lsha = hashlib.sha256(raw).hexdigest()
        if rsha and lsha != rsha:
            raise RuntimeError(f"sha mismatch {fn}")
        json.loads(raw.decode("utf-8"))
        lp = dest_dir / fn
        lp.write_bytes(raw)
        saved.append({"file": fn, "local_path": str(lp), "bytes": len(raw), "sha256": lsha[:16]})
    return {"dest_dir": str(dest_dir), "files": saved}


def ensure_keepalive_on_w0(key_path: str) -> dict:
    script = r"""set -e
TRAIN_DIR="/home/ma-user/modelarts/user-job-dir/clock/synthetic-training-20261221T022447Z"
if [ ! -f "$TRAIN_DIR/train.py" ]; then
    echo "===KA===NO_TRAIN_PY===END==="
    exit 0
fi
OTHER_BUSY=$(python3 - <<'PY'
import re, subprocess
out = subprocess.run(["npu-smi", "info"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=10).stdout
in_p = False
pids = []
for ln in out.splitlines():
    if "Process id" in ln:
        in_p = True
        continue
    if not in_p or not ln.startswith("|") or "No running processes" in ln:
        continue
    m = re.match(r"^\|\s*\d+(?:\s+\d+)?\s*\|\s*(\d+)\s*\|", ln)
    if m:
        pids.append(int(m.group(1)))
other = []
for pid in sorted(set(pids)):
    try:
        cmd = open(f"/proc/{pid}/cmdline", "rb").read().replace(b"\x00", b" ").decode("utf-8", "replace").strip()
    except Exception:
        cmd = "unknown"
    if "train.py" not in cmd:
        other.append(f"{pid}:{cmd[:60]}")
print(",".join(other))
PY
)
if [ -n "$OTHER_BUSY" ]; then
    echo "===KA===SKIPPED_OTHER_BUSY $OTHER_BUSY===END==="
    exit 0
fi
PYBIN=""
for cand in /home/ma-user/anaconda3/envs/*/bin/python3 /home/ma-user/anaconda3/bin/python3 /usr/local/python*/bin/python3 "$(which python3 2>/dev/null || true)"; do
    if [ -x "$cand" ] && "$cand" -c "import torch, torch_npu" >/dev/null 2>&1; then
        PYBIN="$cand"
        break
    fi
done
if [ -z "$PYBIN" ]; then
    echo "===KA===NO_TORCH_NPU_PYTHON===END==="
    exit 1
fi
source /usr/local/Ascend/cann/set_env.sh 2>/dev/null || true
pkill -TERM -f "[t]rain.py" 2>/dev/null || true
sleep 2
pkill -KILL -f "[t]rain.py" 2>/dev/null || true
sleep 1
cd "$TRAIN_DIR"
PIDS=""
for r in 0 1 2 3 4 5 6 7; do
    nohup "$PYBIN" "$TRAIN_DIR/train.py" "$r" 3600 </dev/null >"$TRAIN_DIR/rank${r}.log" 2>&1 &
    PIDS="$PIDS $!"
done
sleep 4
ALIVE=$(pgrep -fc "[t]rain.py" 2>/dev/null || true)
ALIVE=${ALIVE:-0}
echo "===KA===LAUNCHED py=$PYBIN alive=$ALIVE pids=$PIDS===END==="
"""
    p = subprocess.run(
        ssh_cmd(key_path, "bash --noprofile --norc -s"),
        input=script.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60,
    )
    out = clean_text(p.stdout.decode("utf-8", errors="replace"))
    err = clean_text(p.stderr.decode("utf-8", errors="replace"))
    if "===KA===" in out and "===END===" in out:
        msg = out.split("===KA===", 1)[1].split("===END===", 1)[0].strip()
    else:
        msg = (out + " " + err)[-300:].strip()
    return {"worker": "ma-w0", "rc": p.returncode, "status": msg}


def read_prev_clock_lines(key_path: str) -> list:
    script = (
        "python3 - <<'PY'\n"
        "import glob\n"
        "paths = sorted(glob.glob('/mnt/sfsturbo/tilexr/workspaces/admin/runs/20261224_163407_dc32_fused_64p/run1_bench_w10_i20/node_0_ma-w0/*/rank_0.log'))\n"
        "out = []\n"
        "if paths:\n"
        "    for ln in open(paths[0], encoding='utf-8', errors='replace'):\n"
        "        s = ln.strip()\n"
        "        if 'FULL5_CLOCK' in s or 'FULL5_ITER' in s:\n"
        "            out.append(s)\n"
        "import json\n"
        "print('===CLK===' + json.dumps(out[:50]) + '===END_CLK===')\n"
        "PY\n"
    )
    p = subprocess.run(
        ssh_cmd(key_path, "bash --noprofile --norc -s"),
        input=script.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
    )
    out = clean_text(p.stdout.decode("utf-8", errors="replace"))
    if "===CLK===" in out and "===END_CLK===" in out:
        return json.loads(out.split("===CLK===", 1)[1].split("===END_CLK===", 1)[0].strip())
    return []


def main():
    t0 = time.time()
    key_path = find_ssh_key()
    prev_clock_lines = read_prev_clock_lines(key_path)
    rebuild_info = {"skipped": True, "commit": TARGET_COMMIT}

    remote_py = Path(__file__).with_name("remote_run_dc32_64p.py").read_bytes()
    data = None
    try:
        proc = subprocess.run(
            ssh_cmd(key_path, "python3 -"),
            input=remote_py, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=2400,
        )
        out = clean_text(proc.stdout.decode("utf-8", errors="replace"))
        err = clean_text(proc.stderr.decode("utf-8", errors="replace"))
        if proc.returncode != 0:
            raise RuntimeError(f"rc={proc.returncode} out={out[-1500:]} err={err[-1500:]}")
        data = json.loads(extract_marker(out, "===BEGIN_RUN_RES===", "===END_RUN_RES==="))
        data["rebuild"] = rebuild_info
        data["prev_run_clock_lines"] = prev_clock_lines
        if data.get("status") == "PASS" and data.get("trace_files"):
            run_name = os.path.basename(data["run_dir"].rstrip("/")) + "_t0dma_6f4114f_retest"
            data["downloaded_traces"] = download_trace_files(key_path, data["trace_files"], run_name)
    finally:
        ka = ensure_keepalive_on_w0(key_path)
        if data is not None:
            data["keepalive"] = ka
    data["driver_elapsed_s"] = round(time.time() - t0, 1)
    txt = clean_text(json.dumps(data, ensure_ascii=False))
    if len(txt.encode("utf-8")) > 60000:
        if "profile_summary_text" in data:
            data["profile_summary_text"] = data["profile_summary_text"][:4000]
        txt = clean_text(json.dumps(data, ensure_ascii=False))[:60000]
    print(txt)


if __name__ == "__main__":
    main()
