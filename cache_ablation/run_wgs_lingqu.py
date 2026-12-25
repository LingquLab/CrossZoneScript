#!/usr/bin/env python3
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REMOTE_BUILD_RUN = r"""#!/usr/bin/env bash
set -euo pipefail
WORK_DIR="$1"
DEV="$2"
SRC_DIR="$WORK_DIR/src"
BUILD_DIR="$WORK_DIR/build_wgs"
mkdir -p "$BUILD_DIR"

# Auto-pick requested dev if idle, else pick first idle dev 0..7
if ! npu-smi info -t proc-mem -i "$DEV" 2>&1 | grep -q "No process in device"; then
  DEV=""
  for d in 0 1 2 3 4 5 6 7; do
    if npu-smi info -t proc-mem -i "$d" 2>&1 | grep -q "No process in device"; then
      DEV="$d"
      break
    fi
  done
  if [ -z "$DEV" ]; then
    echo "NO_IDLE_NPU" >&2
    exit 4
  fi
fi

set +u
if [ -f /usr/local/Ascend/cann-9.2.0/set_env.sh ]; then
  source /usr/local/Ascend/cann-9.2.0/set_env.sh
elif [ -f /usr/local/Ascend/ascend-toolkit/set_env.sh ]; then
  source /usr/local/Ascend/ascend-toolkit/set_env.sh
fi
set -u
export CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts
AH="${ASCEND_HOME_PATH:-/usr/local/Ascend/cann-9.2.0}"

ADV_INC="$AH/aarch64-linux/asc/include/adv_api"
[ -d "$ADV_INC" ] || ADV_INC="$AH/asc/include/adv_api"
ACL_INC="$AH/include"
[ -f "$ACL_INC/acl/acl.h" ] || ACL_INC="$AH/aarch64-linux/include"
ACL_LIB="$AH/lib64"
[ -f "$ACL_LIB/libascendcl.so" ] || ACL_LIB="$AH/aarch64-linux/lib64"

echo "===ENV=== host=$(hostname) dev=$DEV AH=$AH"
echo "===COMPILE_START==="
bisheng -O2 --npu-arch=dav-3510 --cce-aicore-only \
  -DMEGAMOE_CACHE_ABLATION \
  -mllvm -enable-hiipu-vf-loop-unroll \
  -mllvm -cce-aicore-dcpreload-args=false \
  -Wno-deprecated-declarations -std=c++20 \
  -I"$SRC_DIR/deep_gemm/include" \
  -I"$ADV_INC" \
  -c "$SRC_DIR/tests/megamoe_pooled/wgs_cache_ablation_npu.asc" \
  -o "$BUILD_DIR/wgs_cache_ablation_npu.rel.o"

ld.lld -m aicorelinux -Ttext 0 --no-mmap-output-file \
  "$BUILD_DIR/wgs_cache_ablation_npu.rel.o" \
  -o "$BUILD_DIR/wgs_cache_ablation_npu.o"

g++ -std=c++20 -O2 -DMEGAMOE_CACHE_ABLATION \
  -I"$SRC_DIR/deep_gemm/include" \
  -I"$ACL_INC" \
  "$SRC_DIR/tests/megamoe_pooled/wgs_cache_ablation_npu_host.cpp" \
  -L"$ACL_LIB" -lascendcl -Wl,-rpath,"$ACL_LIB" \
  -o "$BUILD_DIR/wgs_cache_ablation_npu_host"
echo "===COMPILE_OK==="

"$BUILD_DIR/wgs_cache_ablation_npu_host" "$BUILD_DIR/wgs_cache_ablation_npu.o" "$DEV" 10 30 | tee "$WORK_DIR/wgs_ablation.log"

sleep 1
echo "===AFTER_NPU==="
npu-smi info -t proc-mem -i "$DEV" 2>&1 | grep -E "No process|Process id" | head -n 3 || true
"""


def clean(s: str) -> str:
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", s.replace("\r", ""))


def fail(msg: str, rc: int = 1) -> None:
    sys.stderr.write(clean(msg)[:2800] + "\n")
    sys.exit(rc)


def parse_args() -> tuple[str, str, str]:
    p = argparse.ArgumentParser()
    p.add_argument("--args-file", default="")
    p.add_argument("--host", default="")
    p.add_argument("--dev", default="0")
    p.add_argument("--pw", default="")
    ns, _ = p.parse_known_args()
    host, dev, pw = ns.host, ns.dev, ns.pw
    if ns.args_file and Path(ns.args_file).is_file():
        obj = json.loads(Path(ns.args_file).read_text(encoding="utf-8"))
        host = host or str(obj.get("host", ""))
        dev = str(obj.get("dev", dev))
        pw = pw or str(obj.get("pw", ""))
    if not host or not pw:
        fail(f"missing host/pw args; argv={sys.argv[1:]}")
    return host, dev, pw


def run_ssh(ssh_bin: str, host: str, pw: str, remote_cmd: str, stdin_bytes: bytes | None = None, timeout: int = 300):
    is_msys = ("git" in ssh_bin.lower() and "usr" in ssh_bin.lower())
    suffix = ".sh" if is_msys else ".bat"
    fd, ask = tempfile.mkstemp(prefix="ask_", suffix=suffix)
    try:
        with os.fdopen(fd, "w", newline="\n" if is_msys else "\r\n") as f:
            if is_msys:
                f.write('#!/bin/sh\nprintf "%s\\n" "$ASK_PW"\n')
            else:
                f.write("@echo off\necho %ASK_PW%\n")
        os.chmod(ask, 0o700)
        env = os.environ.copy()
        env["SSH_ASKPASS"] = ask.replace("\\", "/") if is_msys else ask
        env["SSH_ASKPASS_REQUIRE"] = "force"
        env["DISPLAY"] = "dummy:0"
        env["ASK_PW"] = pw
        null_dev = "NUL" if os.name == "nt" else "/dev/null"
        cmd = [
            ssh_bin,
            "-o", "StrictHostKeyChecking=no",
            "-o", f"UserKnownHostsFile={null_dev}",
            "-o", "ConnectTimeout=10",
            "-o", "PubkeyAuthentication=no",
            "-o", "PreferredAuthentications=password,keyboard-interactive",
            f"root@{host}",
            remote_cmd,
        ]
        return subprocess.run(
            cmd,
            env=env,
            input=stdin_bytes if stdin_bytes is not None else b"",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout,
        )
    finally:
        try:
            os.unlink(ask)
        except OSError:
            pass


def main() -> None:
    host, dev, pw = parse_args()
    ssh_bin = shutil.which("ssh") or "ssh"
    here = Path(__file__).resolve().parent
    ov_tar = here / "wgs_overlay.tar.gz"
    if not ov_tar.is_file():
        fail(f"missing tarball in {here}")

    work_dir = "/tmp/tilexr/d00943142/gs_ablation_lingqu"
    r1 = run_ssh(
        ssh_bin, host, pw,
        f"set -e; test -d {work_dir}/src; tar -xzf - -C {work_dir}/src; echo OV_OK",
        stdin_bytes=ov_tar.read_bytes(),
        timeout=60,
    )
    if r1.returncode != 0 or b"OV_OK" not in r1.stdout:
        fail(f"overlay upload rc={r1.returncode} err={r1.stderr.decode('utf-8','replace')[-600:]}")

    r2 = run_ssh(
        ssh_bin, host, pw,
        f"cat > {work_dir}/run_wgs.sh && bash {work_dir}/run_wgs.sh {work_dir} {dev}",
        stdin_bytes=REMOTE_BUILD_RUN.encode("utf-8"),
        timeout=300,
    )
    out = clean(r2.stdout.decode("utf-8", errors="replace"))
    err = clean(r2.stderr.decode("utf-8", errors="replace"))
    if r2.returncode != 0:
        fail(f"run rc={r2.returncode}\nERR:\n{err[-1800:]}\nOUT:\n{out[-1200:]}")
    print(out[:60000])


if __name__ == "__main__":
    main()
