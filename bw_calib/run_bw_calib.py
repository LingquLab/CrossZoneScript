#!/usr/bin/env python3
import argparse
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path


def make_askpass(pw: str):
    td = tempfile.mkdtemp(prefix="cz_ask_")
    ap = os.path.join(td, "ask.sh")
    with open(ap, "w", newline="\n") as f:
        f.write('#!/bin/sh\nprintf "%s\\n" "$CZ_SSH_PW"\n')
    os.chmod(ap, 0o700)
    env = os.environ.copy()
    env["SSH_ASKPASS"] = ap.replace("\\", "/")
    env["SSH_ASKPASS_REQUIRE"] = "force"
    env["DISPLAY"] = "none"
    env["CZ_SSH_PW"] = pw
    return td, ap, env


def ssh_opts():
    return [
        "-o", "StrictHostKeyChecking=no",
        "-o", "UserKnownHostsFile=/dev/null",
        "-o", "ConnectTimeout=15",
        "-o", "PreferredAuthentications=password,keyboard-interactive",
        "-o", "PubkeyAuthentication=no",
    ]


def ssh_run(host: str, env: dict, cmd: str, stdin_bytes=None, timeout=180):
    r = subprocess.run(
        ["ssh", *ssh_opts(), f"root@{host}", cmd],
        env=env,
        input=stdin_bytes,
        capture_output=True,
        timeout=timeout,
    )
    return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")


def pack_src_tar(src_dir: Path) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tf:
        for root, _, files in os.walk(src_dir):
            for fn in sorted(files):
                full = Path(root) / fn
                rel = full.relative_to(src_dir).as_posix()
                data = full.read_bytes().replace(b"\r\n", b"\n")
                info = tarfile.TarInfo(name=rel)
                info.size = len(data)
                info.mode = 0o644
                tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def parse_aic_count(text: str, default_val: int = 32) -> int:
    m = re.search(r"Aicore Count\s*:\s*(\d+)", text, re.IGNORECASE)
    if m:
        return int(m.group(1))
    return default_val


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--args-file", required=True)
    cli = p.parse_args()
    cfg = json.loads(Path(cli.args_file).read_text(encoding="utf-8"))
    host = cfg["host"]
    pw = cfg["pw"]
    slices = cfg.get("slices", "512,1024,2048,4096,8192,16384,32768")

    script_dir = Path(__file__).resolve().parent
    src_dir = script_dir / "src"

    td, ap, env = make_askpass(pw)
    try:
        rc, out, err = ssh_run(
            host, env,
            "echo ===NPU0===; npu-smi info -t common -i 0 | grep -iE 'Name|Aicore|HBM|DDR|Chip'; "
            "echo ===NPU5===; npu-smi info -t common -i 5 | grep -iE 'Name|Aicore|HBM|DDR|Chip'; "
            "echo ===CANN===; cat /usr/local/Ascend/cann-9.2.0/version.cfg 2>/dev/null | head -n 5; "
            "which cmake g++ 2>/dev/null || true",
            timeout=30,
        )
        if rc != 0:
            print(f"PROBE_FAIL rc={rc} err={err[-300:]}")
            sys.exit(1)
        print(out.strip())

        sec0 = out.split("===NPU5===")[0]
        sec5 = out.split("===NPU5===")[1] if "===NPU5===" in out else ""
        aic0 = parse_aic_count(sec0, 32)
        aic5 = parse_aic_count(sec5, 32)
        print(f"DETECTED_AIC: npu0={aic0} npu5={aic5}")

        tar_bytes = pack_src_tar(src_dir)
        rc, out, err = ssh_run(
            host, env,
            "rm -rf /tmp/tilexr_bw_calib_run && mkdir -p /tmp/tilexr_bw_calib_run && tar -C /tmp/tilexr_bw_calib_run -xf -",
            stdin_bytes=tar_bytes,
            timeout=30,
        )
        if rc != 0:
            print(f"UPLOAD_FAIL rc={rc} err={err[-300:]}")
            sys.exit(1)

        build_cmd = r"""
set -euo pipefail
source /usr/local/Ascend/cann-9.2.0/set_env.sh 2>/dev/null || source /usr/local/Ascend/cann/set_env.sh
cd /tmp/tilexr_bw_calib_run
ARCH=$(uname -m)
CANN=${ASCEND_HOME_PATH:-/usr/local/Ascend/cann-9.2.0}
PLATFORM="${CANN}/${ARCH}-linux"
mkdir -p build_calib
if command -v cmake >/dev/null 2>&1; then
    cmake -S tools/bw_calibration -B build_calib -DTILEXR_ROOT=/tmp/tilexr_bw_calib_run >/dev/null
    cmake --build build_calib -j >/dev/null
else
    bisheng -O2 -x asc --npu-arch=dav-3510 --cce-aicore-only -std=gnu++17 \
      -Itools/bw_calibration -Iinclude \
      -I${CANN}/compiler/tikcpp -I${CANN}/compiler/tikcpp/tikcfw \
      -I${CANN}/compiler/tikcpp/tikcfw/impl -I${CANN}/compiler/tikcpp/tikcfw/interface \
      -I${PLATFORM}/tikcpp -I${PLATFORM}/tikcpp/tikcfw \
      -I${PLATFORM}/tikcpp/tikcfw/impl -I${PLATFORM}/tikcpp/tikcfw/interface \
      -I${PLATFORM}/include -I${PLATFORM}/include/ascendc/basic_api \
      -I${PLATFORM}/include/ascendc/basic_api/interface \
      -I${PLATFORM}/pkg_inc -I${PLATFORM}/pkg_inc/runtime \
      -c tools/bw_calibration/bw_calibration_kernel.cpp -o build_calib/bw_calibration_kernel.o
    g++ -std=c++14 -O2 -Wall -Wextra -Werror \
      -Itools/bw_calibration -Iinclude -I${PLATFORM}/include \
      tools/bw_calibration/bw_calibration.cpp \
      -L${PLATFORM}/lib64 -L${CANN}/lib64 -lascendcl \
      -o build_calib/tilexr_bw_calibrate
fi
echo BUILD_OK
"""
        rc, out, err = ssh_run(host, env, build_cmd, timeout=120)
        if rc != 0:
            print(f"BUILD_FAIL rc={rc}")
            print(out[-1200:])
            print(err[-1500:])
            sys.exit(1)
        print("BUILD_OK")

        for label, dev, peer, aic_cnt in [
            ("SKU_56GiB_NPU0", 0, 1, aic0),
            ("SKU_96GiB_NPU5", 5, 7, aic5),
        ]:
            run_cmd = (
                "set -euo pipefail\n"
                "source /usr/local/Ascend/cann-9.2.0/set_env.sh 2>/dev/null || source /usr/local/Ascend/cann/set_env.sh\n"
                "cd /tmp/tilexr_bw_calib_run\n"
                f"./build_calib/tilexr_bw_calibrate --kernel ./build_calib/bw_calibration_kernel.o "
                f"--device {dev} --peer-device {peer} --aic-count {aic_cnt} "
                f"--quick --slices {slices} --iters 5 --warmup 1\n"
            )
            rc, out, err = ssh_run(host, env, run_cmd, timeout=180)
            print(f"=== {label} (aic={aic_cnt}) rc={rc} ===")
            if rc != 0:
                print(out[-1000:])
                print(err[-1000:])
            else:
                for ln in out.splitlines():
                    if ln.startswith(("TileXR", "Subj", "AIV", "AIC", "[第三层", "  AIV")):
                        print(ln)

        ssh_run(host, env, "rm -rf /tmp/tilexr_bw_calib_run", timeout=20)
    finally:
        try:
            os.remove(ap)
            os.rmdir(td)
        except Exception:
            pass


if __name__ == "__main__":
    main()
