#!/usr/bin/env python3
"""Cross-zone benchmark: compare 69bcc19 vs origin/pooled-dev vs migrated resident6 weights + W+G/W+G+S."""

from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile

SCRIPT_DIR = Path(__file__).resolve().parent
MAX_STDOUT_BYTES = 50 * 1024
HARNESS_FILES = (
    "weights_resident6.patch",
    "w_130us_bench.asc",
    "w_130us_host.cpp",
    "wgs_paced_expander.hpp",
    "wgs_gmm_ablation.hpp",
    "wgs_gmm_m256n256.hpp",
    "wgs_ep64_bench.asc",
    "wgs_ep64_profiled.asc",
    "wgs_ep64_host.cpp",
)
COMPACT_PREFIXES = (
    "HOST=", "REPO=", "PATCH_OK", "R6_ORIG", "W130_BENCH",
    "=== WGS EP64 TEST", "WGS_POOLMAP", "WGS_VERIFY", "WGS_BENCH",
    "=== [FULL5 PROFILE", "Pool W (", "Pool G (", "Pool S (",
    "G Bubble Causes", "SharedGMM1:", "SharedGMM2:", "GMM1 ", "GMM2 ",
    "AIC busy:", "Idle causes", "AIC-coloc", "WGS_DONE",
    "--- [FINE W]", "e=", "WARN:",
)

IDLE_HBM_PROBE_SRC = r"""import json, re, subprocess
o = subprocess.run(["npu-smi", "info"], capture_output=True, text=True, errors="replace").stdout
ol = subprocess.run(["npu-smi", "info", "-l"], capture_output=True, text=True, errors="replace").stdout
ids = [int(m.group(1)) for ln in ol.splitlines() for m in [re.search(r"NPU ID\s*:\s*(\d+)", ln)] if m]
busy = set()
hbm_mb = {}
health = {}
inp = False
cur_id = None
for ln in o.splitlines():
    if "Process id" in ln and "Process name" in ln:
        inp = True
        cur_id = None
        continue
    s = ln.strip()
    if not s.startswith("|"):
        continue
    if inp:
        if "No running processes" not in s:
            pts = [p.strip() for p in s.strip("|").split("|")]
            m = re.match(r"(\d+)", pts[0]) if pts else None
            if m:
                busy.add(int(m.group(1)))
    else:
        pts = [p.strip() for p in s.strip("|").split("|")]
        if not pts:
            continue
        m_id = re.match(r"^(\d+)$", pts[0])
        if m_id:
            cur_id = int(m_id.group(1))
            if len(pts) >= 3 and pts[2]:
                health[str(cur_id)] = pts[2]
        elif cur_id is not None and pts[0] == "" and len(pts) >= 4:
            pairs = re.findall(r"(\d+)\s*/\s*(\d+)", pts[-1])
            if pairs:
                hbm_mb[str(cur_id)] = int(pairs[-1][1])
            cur_id = None
idle = [i for i in ids if i not in busy]
print("__IDLE_JSON__" + json.dumps({"ids": ids, "busy": sorted(busy), "idle": idle, "hbm_mb": hbm_mb, "health": health}))
"""

SELECT_DEV_SRC = r"""import json, sys
prefer_hbm = int(sys.argv[1])
lines = [ln for ln in sys.stdin if ln.startswith("__IDLE_JSON__")]
if not lines:
    sys.exit("ERROR: Failed to parse npu-smi output")
d = json.loads(lines[-1].removeprefix("__IDLE_JSON__"))
idle = [int(x) for x in d.get("idle", [])]
hbm_mb = {int(k): int(v) for k, v in d.get("hbm_mb", {}).items()}
health = {int(k): str(v) for k, v in d.get("health", {}).items()}
ok_idle = [i for i in idle if health.get(i, "OK").upper() == "OK"]
if not ok_idle:
    sys.exit(f"ERROR: No healthy (OK) idle NPU found: {d}")
ok_pref = [i for i in ok_idle if prefer_hbm > 0 and hbm_mb.get(i, 0) >= prefer_hbm]
dev = sorted(ok_pref)[0] if ok_pref else sorted(ok_idle)[0]
print(f"{dev} {hbm_mb.get(dev, 0)} {health.get(dev, 'UNK')}")
"""


def _sanitize_text(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return "".join(ch for ch in text if ch in ("\n", "\t") or ord(ch) >= 0x20)


def _fail(msg: str) -> int:
    clean = _sanitize_text(msg)
    data = clean.encode("utf-8", errors="replace")
    if len(data) > 2500:
        clean = "...(tail)\n" + data[-2400:].decode("utf-8", errors="ignore")
    sys.stderr.write(clean + "\n")
    return 1


def _validate_safe_token(value: str, label: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9._-]+", value):
        raise ValueError(f"Invalid {label}: {value!r}")
    return value


def _find_ssh_bin() -> str:
    win_ssh = Path("C:/Windows/System32/OpenSSH/ssh.exe")
    if win_ssh.is_file():
        return str(win_ssh)
    return shutil.which("ssh") or "ssh"


def _ssh_base_args(ssh_bin: str, user: str, host: str, port: int) -> list[str]:
    return [
        ssh_bin, "-p", str(port),
        "-o", "BatchMode=yes", "-o", "ConnectTimeout=15",
        "-o", "StrictHostKeyChecking=accept-new", "-o", "UpdateHostKeys=no",
        f"{user}@{host}",
    ]


def _run_git(argv: list[str], cwd: Path, timeout: int = 180) -> str:
    env = os.environ.copy()
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="Never")
    proc = subprocess.run(
        ["git", *argv], cwd=str(cwd), env=env, capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=timeout,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(argv[:3])} failed (rc={proc.returncode}): {proc.stderr.strip()[-400:]}")
    return proc.stdout.strip()


def ensure_commits_in_bare(repo_url: str, commits: list[str]) -> Path:
    cache_root = Path.cwd() / "repo_cache"
    cache_root.mkdir(parents=True, exist_ok=True)
    bare_dir = cache_root / "DeepGEMM-Ascend.git"
    if not (bare_dir / "HEAD").is_file():
        _run_git(["clone", "--bare", "--no-tags", repo_url, str(bare_dir)], cache_root, timeout=180)
    for sha in commits:
        try:
            obj_type = _run_git(["cat-file", "-t", sha], bare_dir, timeout=30)
        except RuntimeError:
            _run_git(["fetch", "--no-tags", "origin", sha], bare_dir, timeout=180)
            obj_type = _run_git(["cat-file", "-t", sha], bare_dir, timeout=30)
        if obj_type != "commit":
            raise RuntimeError(f"Expected commit object for {sha}, got {obj_type!r}")
    return bare_dir


def _upload_tarball(ssh_base: list[str], archive: Path, remote_dir: str,
                    replace_dir: bool, post_cmd: str = "", timeout: int = 240) -> None:
    parent_q = shlex.quote(Path(remote_dir).parent.as_posix())
    dest_q = shlex.quote(remote_dir)
    if replace_dir:
        stage_q = shlex.quote(f"{remote_dir}.stage.{os.getpid()}")
        old_q = shlex.quote(f"{remote_dir}.old.{os.getpid()}")
        cmd = (
            f"set -e; mkdir -p {parent_q}; rm -rf {stage_q}; mkdir -p {stage_q}; "
            f"tar -xzf - -C {stage_q}; {post_cmd}"
            f"if [ -e {dest_q} ]; then mv {dest_q} {old_q}; fi; "
            f"mv {stage_q} {dest_q}; rm -rf {old_q}; echo __UPLOAD_OK__"
        )
    else:
        cmd = f"set -e; mkdir -p {dest_q}; tar -xzf - -C {dest_q}; {post_cmd}echo __UPLOAD_OK__"
    with open(archive, "rb") as f_in:
        proc = subprocess.run([*ssh_base, cmd], stdin=f_in, capture_output=True, timeout=timeout)
    if proc.returncode != 0 or b"__UPLOAD_OK__" not in proc.stdout:
        err = _sanitize_text(proc.stderr.decode("utf-8", errors="replace")).strip()[-400:]
        raise RuntimeError(f"tar|ssh upload to {remote_dir} failed (rc={proc.returncode}): {err}")


def _remote_repo_matches(ssh_base: list[str], remote_repo: str, commit: str) -> bool:
    marker_q = shlex.quote(f"{remote_repo}/.commit")
    proc = subprocess.run([*ssh_base, f"cat {marker_q} 2>/dev/null || true"], capture_output=True, timeout=30)
    if proc.returncode != 0:
        err = _sanitize_text(proc.stderr.decode("utf-8", errors="replace")).strip()[-400:]
        raise RuntimeError(f"Remote marker check failed (rc={proc.returncode}): {err}")
    return proc.stdout.decode("utf-8", errors="replace").strip() == commit


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", required=True)
    cli = parser.parse_args()

    try:
        params = json.loads(Path(cli.args_file).read_text(encoding="utf-8"))
        host = str(params["host"]).strip()
        if not host or any(ch.isspace() for ch in host):
            return _fail(f"Invalid host: {host!r}")
        user = _validate_safe_token(str(params.get("user", "root")), "user")
        port = int(params.get("port", 22))
        if not (1 <= port <= 65535):
            return _fail(f"Invalid port: {port}")
        repo_url = str(params["repo_url"])
        commit_69 = str(params["commit_69bcc19"])
        commit_dev = str(params["commit_dev"])
        for sha in (commit_69, commit_dev):
            if not re.fullmatch(r"[0-9a-f]{40}", sha):
                return _fail(f"Invalid commit sha: {sha!r}")
        remote_root = str(params.get("remote_root", "/tmp/tilexr_linzhen_w130")).rstrip("/")
        if not remote_root.startswith("/") or any(ch.isspace() for ch in remote_root):
            return _fail(f"Invalid remote_root: {remote_root!r}")
        prefer_hbm_mb = int(params.get("prefer_hbm_mb", 98304))

        ssh_bin = _find_ssh_bin()
        ssh_base = _ssh_base_args(ssh_bin, user, host, port)

        repo_69 = f"{remote_root}/repo_69bcc19"
        repo_dev_base = f"{remote_root}/repo_dev_base"
        repo_dev_opt = f"{remote_root}/repo_dev_opt"
        build_dir = f"{remote_root}/build"
        results_dir = f"{remote_root}/results"

        # Upload both exact upstream commits if not already cached remotely
        need_69 = not _remote_repo_matches(ssh_base, repo_69, commit_69)
        need_dev = not _remote_repo_matches(ssh_base, repo_dev_base, commit_dev)
        if need_69 or need_dev:
            to_fetch = ([commit_69] if need_69 else []) + ([commit_dev] if need_dev else [])
            bare_dir = ensure_commits_in_bare(repo_url, to_fetch)
            with tempfile.TemporaryDirectory(prefix="w130-arc-") as tmp:
                for do_it, sha, dest in ((need_69, commit_69, repo_69), (need_dev, commit_dev, repo_dev_base)):
                    if not do_it:
                        continue
                    arc = Path(tmp) / f"{sha[:7]}.tar.gz"
                    _run_git(["archive", "--format=tar.gz", "-o", str(arc), sha], bare_dir, timeout=180)
                    stage_marker_q = shlex.quote(f"{dest}.stage.{os.getpid()}/.commit")
                    post_cmd = f"printf '%s\\n' {shlex.quote(sha)} > {stage_marker_q}; "
                    _upload_tarball(ssh_base, arc, dest, replace_dir=True, post_cmd=post_cmd, timeout=240)

        # Upload harness + exact weights_resident6.patch
        with tempfile.TemporaryDirectory(prefix="w130-tar-") as tmp:
            arc = Path(tmp) / "harness.tar.gz"
            with tarfile.open(arc, "w:gz") as tf:
                for name in HARNESS_FILES:
                    fp = SCRIPT_DIR / name
                    if not fp.is_file():
                        raise FileNotFoundError(f"Missing harness file: {fp}")
                    tf.add(str(fp), arcname=name)
            _upload_tarball(ssh_base, arc, build_dir, replace_dir=False, timeout=60)

        idle_b64 = base64.b64encode(IDLE_HBM_PROBE_SRC.encode("utf-8")).decode("ascii")
        select_b64 = base64.b64encode(SELECT_DEV_SRC.encode("utf-8")).decode("ascii")
        remote_bash = f"""set -euo pipefail
ROOT={shlex.quote(remote_root)}
REPO_69={shlex.quote(repo_69)}
REPO_BASE={shlex.quote(repo_dev_base)}
REPO_OPT={shlex.quote(repo_dev_opt)}
BUILD={shlex.quote(build_dir)}
RESULTS={shlex.quote(results_dir)}
mkdir -p "$RESULTS" "$ROOT/jit_cache" "$ROOT/pycache" "$BUILD/r6_orig"
export ASCEND_CACHE_PATH="$ROOT/jit_cache"
export PYTHONPYCACHEPREFIX="$ROOT/pycache"

if [ -f /usr/local/Ascend/cann/set_env.sh ]; then
  source /usr/local/Ascend/cann/set_env.sh >/dev/null 2>&1
elif [ -f /usr/local/Ascend/ascend-toolkit/set_env.sh ]; then
  source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null 2>&1
else
  echo "ERROR: No Ascend set_env.sh found" >&2
  exit 1
fi

echo "STAGE=apply_patch" >&2
rm -rf "$REPO_OPT"
cp -a "$REPO_BASE" "$REPO_OPT"
(cd "$REPO_OPT" && patch -p1 --forward --batch < "$BUILD/weights_resident6.patch") >/dev/null

echo "STAGE=select_npu" >&2
DEV_LINE=$(python3 -c "import base64; exec(base64.b64decode('{idle_b64}').decode())" | python3 -c "import base64; exec(base64.b64decode('{select_b64}').decode())" {prefer_hbm_mb})
read -r TARGET_DEV TARGET_HBM TARGET_HEALTH <<< "$DEV_LINE"
BOARD_STR=$( (npu-smi info -t board -i "$TARGET_DEV" 2>&1 || true) | grep -E "NPU Name|Chip Version|Firmware Version" | sed 's/^[[:space:]]*//; s/[[:space:]]*:[[:space:]]*/=/' | tr '\\n' ' ' | sed 's/ $//' || true )

REPORT="$RESULTS/w_130us_report.txt"
: > "$REPORT"
echo "HOST=$(hostname) DEVICE=$TARGET_DEV HBM_MB=$TARGET_HBM HEALTH=$TARGET_HEALTH BOARD=[$BOARD_STR] CANN=$ASCEND_HOME_PATH C69={commit_69[:7]} CDEV={commit_dev[:7]}" >> "$REPORT"
echo "PATCH_OK" >> "$REPORT"

ADV1="$ASCEND_HOME_PATH/aarch64-linux/asc/include/adv_api"
ADV2="$ASCEND_HOME_PATH/asc/include/adv_api"

build_w_obj() {{
  local repo="$1" out="$2" extra_flag="$3" extra_def="$4"
  CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts "$ASCEND_HOME_PATH/bin/bisheng" \
    -O2 --npu-arch=dav-3510 --cce-aicore-only \
    -mllvm -enable-hiipu-vf-loop-unroll \
    -mllvm -cce-aicore-dcpreload-args=false \
    $extra_flag $extra_def \
    -Wno-deprecated-declarations -std=c++20 \
    -I"$repo/deep_gemm/include" -I"$ADV1" -I"$ADV2" \
    -c "$BUILD/w_130us_bench.asc" -o "$out.rel.o"
  "$ASCEND_HOME_PATH/bin/ld.lld" -m aicorelinux -Ttext 0 --no-mmap-output-file \
    "$out.rel.o" -o "$out"
}}

echo "STAGE=compile_r6_orig" >&2
CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts "$ASCEND_HOME_PATH/bin/bisheng" \
  -O2 --npu-arch=dav-3510 --cce-aicore-only \
  -mllvm -enable-hiipu-vf-loop-unroll \
  -mllvm -cce-aicore-dcpreload-args=false \
  --cce-disable-vf-stack-reserved-ubuf \
  -Wno-deprecated-declarations -std=c++20 \
  -DRESIDENT6_TRACE=0 \
  -I"$REPO_69/deep_gemm/include" -I"$ADV1" -I"$ADV2" \
  -c "$REPO_69/tests/megamoe_pooled/resident_weights/device.asc" -o "$BUILD/r6_orig/resident-perf.rel.o"
"$ASCEND_HOME_PATH/bin/ld.lld" -m aicorelinux -Ttext 0 --no-mmap-output-file \
  "$BUILD/r6_orig/resident-perf.rel.o" -o "$BUILD/r6_orig/resident-perf.o"
g++ -O2 -std=c++20 -I"$REPO_69/deep_gemm/include" -I"$ASCEND_HOME_PATH/include" \
  "$REPO_69/tests/megamoe_pooled/resident_weights/host.cpp" \
  -L"$ASCEND_HOME_PATH/lib64" -Wl,-rpath,"$ASCEND_HOME_PATH/lib64" -lascendcl \
  -o "$BUILD/r6_orig/resident-runner"

echo "STAGE=compile_dev_w" >&2
build_w_obj "$REPO_BASE" "$BUILD/dev_base.o" "--cce-disable-vf-stack-reserved-ubuf" ""
build_w_obj "$REPO_OPT"  "$BUILD/dev_opt_flag.o" "--cce-disable-vf-stack-reserved-ubuf" ""
build_w_obj "$REPO_OPT"  "$BUILD/dev_opt_noflag.o" "" ""
build_w_obj "$REPO_OPT"  "$BUILD/dev_opt_nac.o" "--cce-disable-vf-stack-reserved-ubuf" "-DW_FORCE_STORE_NAC"
g++ -std=c++20 -O2 -Wall -Wextra -Werror \
  -I"$REPO_OPT/deep_gemm/include" -I"$ASCEND_HOME_PATH/include" \
  "$BUILD/w_130us_host.cpp" \
  -L"$ASCEND_HOME_PATH/lib64" -lascendcl -Wl,-rpath,"$ASCEND_HOME_PATH/lib64" \
  -o "$BUILD/w_130us_host"

echo "STAGE=compile_wgs_opt" >&2
CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts "$ASCEND_HOME_PATH/bin/bisheng" \
  -O2 --npu-arch=dav-3510 --cce-aicore-only \
  -mllvm -enable-hiipu-vf-loop-unroll \
  -mllvm -cce-aicore-dcpreload-args=false \
  --cce-disable-vf-stack-reserved-ubuf \
  -Wno-deprecated-declarations -std=c++20 \
  -I"$BUILD" -I"$REPO_OPT/deep_gemm/include" -I"$REPO_OPT/tests/megamoe_pooled" -I"$ADV1" -I"$ADV2" \
  -c "$BUILD/wgs_ep64_bench.asc" -o "$BUILD/wgs_ep64_bench.rel.o"
"$ASCEND_HOME_PATH/bin/ld.lld" -m aicorelinux -Ttext 0 --no-mmap-output-file \
  "$BUILD/wgs_ep64_bench.rel.o" -o "$BUILD/wgs_ep64_bench.o"
CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts "$ASCEND_HOME_PATH/bin/bisheng" \
  -O2 --npu-arch=dav-3510 --cce-aicore-only \
  -mllvm -enable-hiipu-vf-loop-unroll \
  -mllvm -cce-aicore-dcpreload-args=false \
  --cce-disable-vf-stack-reserved-ubuf \
  -Wno-deprecated-declarations -std=c++20 \
  -I"$BUILD" -I"$REPO_OPT/deep_gemm/include" -I"$REPO_OPT/tests/megamoe_pooled" -I"$ADV1" -I"$ADV2" \
  -c "$BUILD/wgs_ep64_profiled.asc" -o "$BUILD/wgs_ep64_profiled.rel.o"
"$ASCEND_HOME_PATH/bin/ld.lld" -m aicorelinux -Ttext 0 --no-mmap-output-file \
  "$BUILD/wgs_ep64_profiled.rel.o" -o "$BUILD/wgs_ep64_profiled.o"
g++ -std=c++20 -O2 -Wall -Wextra -Werror \
  -I"$BUILD" -I"$REPO_OPT/deep_gemm/include" -I"$REPO_OPT/tests/megamoe_pooled" -I"$ASCEND_HOME_PATH/include" \
  "$BUILD/wgs_ep64_host.cpp" \
  -L"$ASCEND_HOME_PATH/lib64" -lascendcl -Wl,-rpath,"$ASCEND_HOME_PATH/lib64" \
  -o "$BUILD/wgs_ep64_host"

echo "STAGE=run_r6_orig" >&2
echo "R6_ORIG check_16 $( "$BUILD/r6_orig/resident-runner" "$BUILD/r6_orig/resident-perf.o" "$TARGET_DEV" 16 check 0 1 1 "$RESULTS" 0 )" >> "$REPORT"
echo "R6_ORIG fix_16 $( "$BUILD/r6_orig/resident-runner" "$BUILD/r6_orig/resident-perf.o" "$TARGET_DEV" 16 perf 20 100 1 "$RESULTS" 0 )" >> "$REPORT"
echo "R6_ORIG rot_16 $( "$BUILD/r6_orig/resident-runner" "$BUILD/r6_orig/resident-perf.o" "$TARGET_DEV" 16 perf 12 80 4 "$RESULTS" 0 )" >> "$REPORT"
echo "R6_ORIG fix_32 $( "$BUILD/r6_orig/resident-runner" "$BUILD/r6_orig/resident-perf.o" "$TARGET_DEV" 32 perf 20 100 1 "$RESULTS" 0 )" >> "$REPORT"
echo "R6_ORIG rot_32 $( "$BUILD/r6_orig/resident-runner" "$BUILD/r6_orig/resident-perf.o" "$TARGET_DEV" 32 perf 12 80 4 "$RESULTS" 0 )" >> "$REPORT"

echo "STAGE=run_dev_w" >&2
"$BUILD/w_130us_host" "$BUILD/dev_base.o"       "$TARGET_DEV" 16 fixed  20 100  0 dev_base_pair_16 >> "$REPORT"
"$BUILD/w_130us_host" "$BUILD/dev_base.o"       "$TARGET_DEV" 16 rotate 12  80  0 dev_base_pair_16 >> "$REPORT"
"$BUILD/w_130us_host" "$BUILD/dev_base.o"       "$TARGET_DEV" 16 cold   10  30  0 dev_base_pair_16 >> "$REPORT"

"$BUILD/w_130us_host" "$BUILD/dev_opt_flag.o"   "$TARGET_DEV" 16 fixed  20 100  0 dev_opt_flag_pair_16 >> "$REPORT"
"$BUILD/w_130us_host" "$BUILD/dev_opt_flag.o"   "$TARGET_DEV" 16 rotate 12  80  0 dev_opt_flag_pair_16 >> "$REPORT"
"$BUILD/w_130us_host" "$BUILD/dev_opt_flag.o"   "$TARGET_DEV" 16 cold   10  30  0 dev_opt_flag_pair_16 >> "$REPORT"
"$BUILD/w_130us_host" "$BUILD/dev_opt_flag.o"   "$TARGET_DEV" 16 fixed  20 100 16 dev_opt_flag_1by1_16 >> "$REPORT"
"$BUILD/w_130us_host" "$BUILD/dev_opt_flag.o"   "$TARGET_DEV" 16 rotate 12  80 16 dev_opt_flag_1by1_16 >> "$REPORT"
"$BUILD/w_130us_host" "$BUILD/dev_opt_flag.o"   "$TARGET_DEV" 16 cold   10  30 16 dev_opt_flag_1by1_16 >> "$REPORT"
"$BUILD/w_130us_host" "$BUILD/dev_opt_flag.o"   "$TARGET_DEV" 32 fixed  20 100  0 dev_opt_flag_pair_32 >> "$REPORT"
"$BUILD/w_130us_host" "$BUILD/dev_opt_flag.o"   "$TARGET_DEV" 32 rotate 12  80  0 dev_opt_flag_pair_32 >> "$REPORT"

"$BUILD/w_130us_host" "$BUILD/dev_opt_noflag.o" "$TARGET_DEV" 16 fixed  20 100  0 dev_opt_noflag_pair_16 >> "$REPORT"
"$BUILD/w_130us_host" "$BUILD/dev_opt_noflag.o" "$TARGET_DEV" 16 cold   10  30  0 dev_opt_noflag_pair_16 >> "$REPORT"

"$BUILD/w_130us_host" "$BUILD/dev_opt_nac.o"    "$TARGET_DEV" 16 fixed  20 100  0 dev_opt_nac_pair_16 >> "$REPORT"
"$BUILD/w_130us_host" "$BUILD/dev_opt_nac.o"    "$TARGET_DEV" 16 cold   10  30  0 dev_opt_nac_pair_16 >> "$REPORT"

echo "STAGE=run_wgs_opt" >&2
"$BUILD/wgs_ep64_host" \
  --bench-bin "$BUILD/wgs_ep64_bench.o" --prof-bin "$BUILD/wgs_ep64_profiled.o" \
  --device "$TARGET_DEV" \
  --tokens 1024 --experts 384 --ranks 64 --topk 6 --shared 1 \
  --hidden 5120 --intermediate 2304 --block-slots 76 \
  --ng 32 --nw 16 --ns 1 \
  --pool-map 1to1-8w8s-dombal --w-mode legacy --w-l2-mode default --gmm-l2-mode normal \
  --gmm-w-reuse none --gmm-x-reuse none --gmm-out-reuse none --gmm-tile m256n256 \
  --gmm-opt 513 --w-slot-gap-us 0 --w-nblock-gap-us 0 \
  --profile-modes cold --warmup 10 --iters 30 --verify 1 \
  --profile-dir "$RESULTS" >> "$REPORT"

"$BUILD/wgs_ep64_host" \
  --bench-bin "$BUILD/wgs_ep64_bench.o" --prof-bin "$BUILD/wgs_ep64_profiled.o" \
  --device "$TARGET_DEV" \
  --tokens 1024 --experts 384 --ranks 64 --topk 6 --shared 1 \
  --hidden 5120 --intermediate 2304 --block-slots 76 \
  --ng 32 --nw 16 --ns 16 \
  --pool-map 1to1-8w8s-dombal --w-mode legacy --w-l2-mode default --gmm-l2-mode normal \
  --gmm-w-reuse none --gmm-x-reuse none --gmm-out-reuse none --gmm-tile m256n256 \
  --gmm-opt 513 --w-slot-gap-us 0 --w-nblock-gap-us 0 \
  --profile-modes cold --warmup 10 --iters 30 --verify 1 \
  --profile-dir "$RESULTS" >> "$REPORT"

echo "__WGS_BEGIN__"
cat "$REPORT"
echo "__WGS_END__"
"""
        proc = subprocess.run(
            [*ssh_base, "bash -s"],
            input=remote_bash.encode("utf-8"),
            capture_output=True,
            timeout=540,
        )
        stdout_txt = proc.stdout.decode("utf-8", errors="replace")
        stderr_txt = proc.stderr.decode("utf-8", errors="replace")
        if proc.returncode != 0 or "__WGS_BEGIN__" not in stdout_txt:
            return _fail(
                f"Remote build/run failed (rc={proc.returncode}).\n"
                f"STDERR:\n{stderr_txt}\nSTDOUT:\n{stdout_txt[-1200:]}"
            )
        body = stdout_txt.split("__WGS_BEGIN__", 1)[1].split("__WGS_END__", 1)[0].strip()
        body = _sanitize_text(body)
        lines = [ln for ln in body.splitlines() if ln.lstrip().startswith(COMPACT_PREFIXES)]
        body = "\n".join(lines)
        data = body.encode("utf-8")
        if len(data) > MAX_STDOUT_BYTES:
            body = data[:MAX_STDOUT_BYTES].decode("utf-8", errors="ignore") + "\n...(truncated)"
        sys.stdout.write(body + "\n")
        return 0
    except SystemExit as exc:
        return _fail(str(exc))
    except Exception as exc:
        return _fail(f"{type(exc).__name__}: {exc}")


if __name__ == "__main__":
    raise SystemExit(main())
