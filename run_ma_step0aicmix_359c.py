#!/usr/bin/env python3
"""Run Step 0aicmix (AIC & AIC+AIV ratio/scaling/BIF-sharing affinity matrix) on ModelArts 359c3b01 dev7 (4000 MHz)."""

from __future__ import annotations

import io
import pathlib
import re
import subprocess
import sys
import tarfile

REPO_ROOT = pathlib.Path(__file__).resolve().parent
ENTRY_HOST = "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
ENTRY_PORT = "32364"
ENTRY_USER = "root"
KEY_PAIR = "public_huabei3_fp8"
DEV_ID = 7
TRIALS = 5


def clean(s: str) -> str:
    s = s.replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f]", "", s)


def find_key() -> pathlib.Path | None:
    for d in (
        pathlib.Path.home() / ".ssh",
        pathlib.Path.home() / "AppData" / "Local" / "CrossZone" / "credentials",
        pathlib.Path.home(),
    ):
        if not d.exists():
            continue
        for p in sorted(d.glob(f"{KEY_PAIR}*")):
            if p.is_file() and not p.name.endswith(".pub"):
                return p
    return None


def make_patch_tar(repo_root: pathlib.Path) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for rel in (
            "ascend_a5_mem_microbench/include/step0_rev.hpp",
            "ascend_a5_mem_microbench/host/mem_microbench_host.cpp",
        ):
            p = repo_root / rel
            data = p.read_bytes().replace(b"\r\n", b"\n")
            ti = tarfile.TarInfo(name=rel)
            ti.size = len(data)
            ti.mode = 0o644
            tf.addfile(ti, io.BytesIO(data))
    return buf.getvalue()


def main() -> int:
    key_file = find_key()
    if key_file is None:
        print("KEY_NOT_FOUND", file=sys.stderr)
        return 2

    entry_ssh = [
        "ssh", "-T",
        "-i", str(key_file),
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=30",
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-p", ENTRY_PORT,
        f"{ENTRY_USER}@{ENTRY_HOST}",
    ]

    r_up = subprocess.run(
        entry_ssh + ["tar -xzf - -C /tmp/tilexr/admin/ma-job-359c3b01/src && echo UP_OK"],
        input=make_patch_tar(REPO_ROOT),
        capture_output=True,
        timeout=60,
    )
    if r_up.returncode != 0 or "UP_OK" not in clean(r_up.stdout.decode("utf-8", "ignore")):
        print(f"UPLOAD_FAIL rc={r_up.returncode}\n{clean(r_up.stderr.decode('utf-8', 'ignore'))[-1000:]}", file=sys.stderr)
        return 3

    remote = f"""set -euo pipefail
DEV={DEV_ID}
SRC_DIR=/tmp/tilexr/admin/ma-job-359c3b01/src
RUN_DIR=/tmp/tilexr/admin/ma-job-359c3b01/run
if [ -f /usr/local/Ascend/cann-9.2.2/set_env.sh ]; then
    source /usr/local/Ascend/cann-9.2.2/set_env.sh
elif [ -f /usr/local/Ascend/cann/set_env.sh ]; then
    source /usr/local/Ascend/cann/set_env.sh
else
    source /usr/local/Ascend/ascend-toolkit/set_env.sh
fi
cd "$SRC_DIR/ascend_a5_mem_microbench"
chmod +x build.sh
./build.sh "$RUN_DIR" "$SRC_DIR/deep_gemm_inc" >&2
UTIL=$(npu-smi info -t usages -i $DEV 2>&1 | awk -F: '/Aicore Usage Rate/{{gsub(/ /,"",$2); print $2; exit}}')
if [ -n "$UTIL" ] && [ "$UTIL" != "0" ]; then
    echo "DEV7_ACTIVE_UTIL=$UTIL" >&2
    exit 11
fi
echo "=== HW_ENV ==="
echo "WORKER=worker-0 HOST=$(hostname) DEV=$DEV PRE_UTIL=${{UTIL:-NA}}"
npu-smi info -t board -i $DEV 2>&1 | grep -iE "Chip|Firmware|Software|Product" || true
npu-smi info -t memory -i $DEV 2>&1 | grep -iE "HBM|Clock|Capacity" | head -n 8 || true
npu-smi info -t common -i $DEV 2>&1 | grep -iE "Aicore Freq|Aicore Count" | head -n 6 || true
echo "=== STEP0AICMIX_OUT ==="
"$RUN_DIR/mem_microbench_host" "$RUN_DIR/mem_microbench.o" $DEV --step 0aicmix --trials {TRIALS}
"""

    r = subprocess.run(entry_ssh + ["bash -s"], input=remote.encode("utf-8"), capture_output=True, timeout=260)
    so = clean(r.stdout.decode("utf-8", "ignore"))
    se = clean(r.stderr.decode("utf-8", "ignore"))
    if r.returncode != 0:
        print(f"REMOTE_RC={r.returncode}\nSTDERR:\n{se[-2000:]}\nSTDOUT:\n{so[-1500:]}", file=sys.stderr)
        return r.returncode
    idx = so.find("=== HW_ENV ===")
    out = so[idx:] if idx >= 0 else so
    print(out[:15500])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
