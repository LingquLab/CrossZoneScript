#!/usr/bin/env python3
"""Upload TileXR bench/t7-ep64-clock-9e2917e9 (34ce94e) and build/reuse non-profiling tilexr_combine_ht_test."""

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import modelarts_workers as mw

ENTRY = {"user": "root", "host": "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com", "port": 31215}
KEY_PAIR = "public_huabei3_fp8"
TARGET_COMMIT = "34ce94ede2144010bc1032e17fe9594502992ae5"
TARGET_BRANCH = "bench/t7-ep64-clock-9e2917e9"
REPO_URL = "https://github.com/LingquLab/TileXR.git"

REMOTE_REPO = "/mnt/sfsturbo/tilexr/workspaces/admin/repos/tilexr_clock_34ce94e"
INSTALL_DIR = "/mnt/sfsturbo/tilexr/workspaces/admin/installs/clock_34ce94e_noprof"
W12_IP = "12.16.36.35"
TARGET_IPS = [
    "12.16.51.135", "12.16.57.27", "12.16.38.63", "12.16.39.43",
    "12.16.36.35", "12.16.29.212", "12.16.25.133", "12.16.46.106",
]


def run_entry(key_path, remote_cmd, timeout=600, stdin_bytes=None):
    ssh_bin = mw.find_openssh_tool("ssh") or "ssh"
    cmd = [
        ssh_bin, "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null", "-o", "ConnectTimeout=15", "-o", "LogLevel=ERROR",
        "-i", str(key_path), "-p", str(ENTRY["port"]), f"{ENTRY['user']}@{ENTRY['host']}",
        remote_cmd,
    ]
    return subprocess.run(cmd, input=stdin_bytes, capture_output=True, timeout=timeout)


def main():
    key_path = mw.find_private_key(KEY_PAIR)
    if not key_path:
        print(json.dumps({"ok": False, "error": f"key not found: {KEY_PAIR}"}))
        return 1

    # Step 1: Check if REMOTE_REPO already has TARGET_COMMIT
    chk = run_entry(key_path, f"cat {shlex.quote(REMOTE_REPO + '/.commit_sha')} 2>/dev/null || true", timeout=30)
    have_repo = TARGET_COMMIT in chk.stdout.decode("utf-8", "replace")

    if not have_repo:
        # Clone on green Windows host and stream tar.gz over ssh stdin
        with tempfile.TemporaryDirectory(prefix="tilexr_clone_") as tmp:
            clone_dir = Path(tmp) / "TileXR"
            g = subprocess.run(
                ["git", "clone", "--depth", "1", "--branch", TARGET_BRANCH, REPO_URL, str(clone_dir)],
                capture_output=True, text=True, timeout=180,
            )
            if g.returncode != 0:
                print(json.dumps({"ok": False, "stage": "git_clone", "rc": g.returncode, "err": g.stderr[-1000:]}))
                return 1
            sha = subprocess.check_output(["git", "-C", str(clone_dir), "rev-parse", "HEAD"], text=True).strip()
            if sha != TARGET_COMMIT:
                print(json.dumps({"ok": False, "stage": "commit_mismatch", "got": sha, "want": TARGET_COMMIT}))
                return 1
            (clone_dir / ".commit_sha").write_text(sha + "\n", encoding="utf-8")

            # Pack tar.gz in memory / temp file excluding .git
            tar_path = Path(tmp) / "repo.tar.gz"
            import tarfile
            with tarfile.open(tar_path, "w:gz") as tf:
                for p in clone_dir.rglob("*"):
                    rel = p.relative_to(clone_dir)
                    if ".git" in rel.parts:
                        continue
                    tf.add(p, arcname=rel.as_posix(), recursive=False)
            tar_bytes = tar_path.read_bytes()

            unpack_cmd = (
                f"set -e; "
                f"STAGE={shlex.quote(REMOTE_REPO + '.stage.' + str(os.getpid()))}; "
                f"rm -rf \"$STAGE\" && mkdir -p \"$STAGE\"; "
                f"tar -xzf - -C \"$STAGE\"; "
                f"rm -rf {shlex.quote(REMOTE_REPO + '.old')}; "
                f"if [ -d {shlex.quote(REMOTE_REPO)} ]; then mv {shlex.quote(REMOTE_REPO)} {shlex.quote(REMOTE_REPO + '.old')}; fi; "
                f"mv \"$STAGE\" {shlex.quote(REMOTE_REPO)}; "
                f"rm -rf {shlex.quote(REMOTE_REPO + '.old')}; "
                f"echo UPLOAD_OK"
            )
            up = run_entry(key_path, unpack_cmd, timeout=180, stdin_bytes=tar_bytes)
            if up.returncode != 0 or b"UPLOAD_OK" not in up.stdout:
                print(json.dumps({
                    "ok": False, "stage": "upload", "rc": up.returncode,
                    "out": up.stdout.decode("utf-8", "replace")[-1000:],
                    "err": up.stderr.decode("utf-8", "replace")[-1000:],
                }))
                return 1

    # Step 2: Build on worker-12 (or reuse if INSTALL_DIR already matches TARGET_COMMIT)
    build_sh = f"""
set -euo pipefail
REPO={shlex.quote(REMOTE_REPO)}
INST={shlex.quote(INSTALL_DIR)}
T9_REPO=/mnt/sfsturbo/tilexr/workspaces/admin/repos/tilexr_t9_opt4
T9_INST=/mnt/sfsturbo/tilexr/workspaces/admin/installs/t9_opt4

# Ensure 3rdparty deps exist (reuse from t9_opt4 if needed)
if [ ! -d "$REPO/3rdparty/spdlog/include" ] && [ -d "$T9_REPO/3rdparty" ]; then
  cp -rn "$T9_REPO/3rdparty/." "$REPO/3rdparty/"
fi

# Check if already built for this exact commit
if [ -x "$INST/bin/tilexr_combine_ht_test" ] && [ -f "$INST/.commit_sha" ] && grep -qx "{TARGET_COMMIT}" "$INST/.commit_sha"; then
  echo "REUSED_EXISTING=clock_34ce94e_noprof"
  sha256sum "$INST/bin/tilexr_combine_ht_test"
  exit 0
fi

# Check if t9_opt4 is identical source AND non-profiling
REUSE_T9=0
if [ -x "$T9_INST/bin/tilexr_combine_ht_test" ] && [ -d "$T9_REPO/src/ep/combine_ht" ]; then
  if diff -rq "$REPO/src/ep/combine_ht" "$T9_REPO/src/ep/combine_ht" >/dev/null 2>&1 \
     && diff -rq "$REPO/src/comm" "$T9_REPO/src/comm" >/dev/null 2>&1 \
     && diff -rq "$REPO/include" "$T9_REPO/include" >/dev/null 2>&1 \
     && diff -rq "$REPO/tests/moonep_combine_ht" "$T9_REPO/tests/moonep_combine_ht" >/dev/null 2>&1; then
    # Verify non-profiling
    if ! "$T9_INST/bin/tilexr_combine_ht_test" --mode send --profile /tmp/_chk_prof 2>&1 | grep -q "TILEXR_ENABLE_PROFILING=ON"; then
      REUSE_T9=0
    else
      REUSE_T9=1
    fi
  fi
fi

if [ "$REUSE_T9" = "1" ]; then
  echo "REUSED_EXISTING=t9_opt4"
  mkdir -p "$(dirname "$INST")"
  rm -rf "${{INST}}.tmp" && cp -a "$T9_INST" "${{INST}}.tmp"
  echo "{TARGET_COMMIT}" > "${{INST}}.tmp/.commit_sha"
  rm -rf "$INST" && mv "${{INST}}.tmp" "$INST"
  sha256sum "$INST/bin/tilexr_combine_ht_test"
  exit 0
fi

# Build fresh on worker-12 local /tmp
if [ -f /usr/local/Ascend/cann-9.2.2/set_env.sh ]; then
  set +u; source /usr/local/Ascend/cann-9.2.2/set_env.sh; set -u
elif [ -f /usr/local/Ascend/ascend-toolkit/set_env.sh ]; then
  set +u; source /usr/local/Ascend/ascend-toolkit/set_env.sh; set -u
fi
export PATH=/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin:$PATH

BLD=/tmp/tilexr/admin/build_34ce94e_noprof
rm -rf "$BLD" && mkdir -p "$BLD"
cmake -S "$REPO" -B "$BLD" -G Ninja \
  -DCMAKE_BUILD_TYPE=Release \
  -DTILEXR_BUILD_UNITEST=OFF \
  -DTILEXR_BUILD_EP=OFF \
  -DTILEXR_BUILD_EP_COMBINE_HT=ON \
  -DTILEXR_EP_COMBINE_HT_SIM_SEND=OFF \
  -DTILEXR_ENABLE_PROFILING=OFF \
  -DBUILD_TESTING=ON \
  -DCMAKE_INSTALL_PREFIX="${{INST}}.tmp"

ninja -C "$BLD" -j 64 tilexr_combine_ht_test
rm -rf "${{INST}}.tmp"
cmake --install "$BLD" --prefix "${{INST}}.tmp"
# Ensure tilexr_combine_ht_acl.json is next to binary
cp -f "$REPO/tests/moonep_combine_ht/tilexr_combine_ht_acl.json" "${{INST}}.tmp/bin/" 2>/dev/null || true
echo "{TARGET_COMMIT}" > "${{INST}}.tmp/.commit_sha"
rm -rf "${{INST}}.old"
if [ -d "$INST" ]; then mv "$INST" "${{INST}}.old"; fi
mv "${{INST}}.tmp" "$INST"
rm -rf "${{INST}}.old"

# Verify host contract + verify profiling is OFF
"$INST/bin/tilexr_combine_ht_test" --mode host
echo "HOST_CONTRACT=PASS"
if "$INST/bin/tilexr_combine_ht_test" --mode pipeline --world 64 --rank 0 --device 0 --iterations 1 --profile /tmp/_chk_prof 2>&1 | grep -q "TILEXR_ENABLE_PROFILING=ON"; then
  echo "PROFILING_OFF_VERIFIED=YES"
else
  echo "PROFILING_OFF_VERIFIED=UNKNOWN"
fi
echo "BUILT_FRESH=YES"
sha256sum "$INST/bin/tilexr_combine_ht_test"
"""

    # Run build_sh on worker-12 via worker-0 ssh
    w12_cmd = f"ssh -o BatchMode=yes -o StrictHostKeyChecking=no -p 2222 {W12_IP} bash -s"
    b = run_entry(key_path, w12_cmd, timeout=480, stdin_bytes=build_sh.encode("utf-8"))
    out = b.stdout.decode("utf-8", "replace")
    err = b.stderr.decode("utf-8", "replace")
    if b.returncode != 0:
        print(json.dumps({"ok": False, "stage": "build", "rc": b.returncode, "out": out[-4000:], "err": err[-2000:]}))
        return 1

    # Refresh NFS cache on all 8 target workers
    refresh_sh = "; ".join(
        f"ssh -o BatchMode=yes -o StrictHostKeyChecking=no -p 2222 {ip} 'ls {INSTALL_DIR}/bin {REMOTE_REPO}/tests/moonep_combine_ht >/dev/null'"
        for ip in TARGET_IPS
    )
    run_entry(key_path, refresh_sh, timeout=30)

    print(json.dumps({"ok": True, "commit": TARGET_COMMIT, "install_dir": INSTALL_DIR, "repo_dir": REMOTE_REPO, "out": out[-3000:]}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
