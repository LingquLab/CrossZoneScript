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

REMOTE_SCRIPT = r"""#!/usr/bin/env bash
set -euo pipefail
WORK_DIR="$1"
DEV="$2"
SRC_DIR="$WORK_DIR/src"
BUILD_DIR="$WORK_DIR/build"
TRACE_DIR="$WORK_DIR/traces"
mkdir -p "$BUILD_DIR" "$TRACE_DIR"
rm -rf "$TRACE_DIR"/*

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

echo "===ENV=== host=$(hostname) dev=$DEV"
for name in cache_ablation_npu gs_cache_ablation_npu wgs_cache_ablation_npu; do
  (
    bisheng -O2 --npu-arch=dav-3510 --cce-aicore-only \
      -DMEGAMOE_CACHE_ABLATION \
      -mllvm -enable-hiipu-vf-loop-unroll \
      -mllvm -cce-aicore-dcpreload-args=false \
      -Wno-deprecated-declarations -std=c++20 \
      -I"$SRC_DIR/deep_gemm/include" \
      -I"$ADV_INC" \
      -c "$SRC_DIR/tests/megamoe_pooled/${name}.asc" \
      -o "$BUILD_DIR/${name}.rel.o"
    ld.lld -m aicorelinux -Ttext 0 --no-mmap-output-file \
      "$BUILD_DIR/${name}.rel.o" \
      -o "$BUILD_DIR/${name}.o"
    g++ -std=c++20 -O2 -DMEGAMOE_CACHE_ABLATION \
      -I"$SRC_DIR/deep_gemm/include" \
      -I"$ACL_INC" \
      "$SRC_DIR/tests/megamoe_pooled/${name}_host.cpp" \
      -L"$ACL_LIB" -lascendcl -Wl,-rpath,"$ACL_LIB" \
      -o "$BUILD_DIR/${name}_host"
  ) &
done
wait
echo "===COMPILE_OK==="

# 1. Standalone G-only (G6: Real6+1 Cold, W=LV X=LV GU=FV Z=FV)
PERFETTO_DIR="$TRACE_DIR" AIV_LAYOUT="orig" CASE_FILTER="G6" \
  "$BUILD_DIR/cache_ablation_npu_host" "$BUILD_DIR/cache_ablation_npu.o" "$DEV" 3 5 | grep -E "^  G6"

# 2. Concurrent G+S (GS-2a: Real6+1 Cold, W=LV X=LV GU=FV Z=FV X2=WT12)
PERFETTO_DIR="$TRACE_DIR" AIV_LAYOUT="orig" CASE_FILTER="GS-2a" \
  "$BUILD_DIR/gs_cache_ablation_npu_host" "$BUILD_DIR/gs_cache_ablation_npu.o" "$DEV" 3 5 0 | grep -E "^  GS-2a"

# 3. Concurrent W+G+S (WGS-1: Cold, WP=FV W=LV X=LV GU=FV Z=FV)
PERFETTO_DIR="$TRACE_DIR" AIV_LAYOUT="orig" CASE_FILTER="WGS-1" \
  "$BUILD_DIR/wgs_cache_ablation_npu_host" "$BUILD_DIR/wgs_cache_ablation_npu.o" "$DEV" 3 5 0 | grep -E "^  WGS-1"

python3 - "$TRACE_DIR" <<'PY'
import base64, os, sys, zlib

tdir = sys.argv[1]
files = ["g_only_G6.tsv", "gs_GS-2a.tsv", "wgs_WGS-1.tsv"]

def pack(drop_fine=False):
    parts = []
    for fn in files:
        p = os.path.join(tdir, fn)
        lines = open(p, encoding="utf-8").read().splitlines()
        kept = []
        for ln in lines:
            cols = ln.split("\t")
            nm = cols[3] if len(cols) > 3 else ""
            if drop_fine and nm in ("Mte2Retire", "FixSync", "S_RowAlpha", "S_TilePipe", "S_RetirePub"):
                continue
            kept.append(ln)
        parts.append(f"###FILE:{fn}###\n" + "\n".join(kept))
    raw = ("\n".join(parts) + "\n").encode("utf-8")
    comp = zlib.compress(raw, 9)
    return base64.b64encode(comp).decode("ascii"), len(raw), len(comp)

b64, raw_len, comp_len = pack(drop_fine=False)
mode = "FULL"
if len(b64) > 50000:
    b64, raw_len, comp_len = pack(drop_fine=True)
    mode = "COMPACT"

print(f"===TRACE_PACK=== mode={mode} raw={raw_len} comp={comp_len} b64={len(b64)}")
print("===B64_BEGIN===")
for i in range(0, len(b64), 1000):
    print(b64[i:i+1000])
print("===B64_END===")
PY
"""


def clean(s: str) -> str:
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", s.replace("\r", ""))


def fail(msg: str, rc: int = 1) -> None:
    sys.stderr.write(clean(msg)[:2800] + "\n")
    sys.exit(rc)


def parse_args():
    p = argparse.ArgumentParser(add_help=False)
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
    ov_tar = here / "perfetto_overlay.tar.gz"
    if not ov_tar.is_file():
        fail(f"missing overlay in {here}")

    work_dir = "/tmp/tilexr/d00943142/aiv_scatter_lingqu"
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
        f"cat > {work_dir}/run_perfetto.sh && bash {work_dir}/run_perfetto.sh {work_dir} {dev}",
        stdin_bytes=REMOTE_SCRIPT.encode("utf-8"),
        timeout=300,
    )
    out = clean(r2.stdout.decode("utf-8", errors="replace"))
    err = clean(r2.stderr.decode("utf-8", errors="replace"))
    if r2.returncode != 0:
        fail(f"run rc={r2.returncode}\nERR:\n{err[-1800:]}\nOUT:\n{out[-1800:]}")
    print(out[:64000])


if __name__ == "__main__":
    main()
