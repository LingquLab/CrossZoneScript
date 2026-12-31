import glob
import json
import os
from pathlib import Path
import subprocess
import sys

HOST = "csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
PORT = "31837"
JOB = "ma-job-438bc214-cfc9-4924-9c12-4203719058b2"
USER = "cbh"
SFS_WS = f"/mnt/sfsturbo/tilexr/workspaces/{USER}"
REPO_DIR = f"{SFS_WS}/repos/DeepGEMM-Ascend"
TMP_ROOT = f"/tmp/tilexr/{USER}/{JOB}"


def find_key():
    keys = [
        p
        for p in glob.glob(os.path.expanduser("~/.ssh/*public_huabei3_fp8*"))
        if not p.endswith(".pub")
    ]
    assert keys, "missing public_huabei3_fp8 private key"
    return keys[0]


def ssh_base(key):
    return [
        "ssh",
        "-i", key,
        "-o", "StrictHostKeyChecking=no",
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=15",
        "-o", "ServerAliveInterval=15",
        "-o", "ServerAliveCountMax=4",
        "-p", PORT,
        f"root@{HOST}",
    ]


def main():
    key = find_key()
    here = Path(__file__).resolve().parent
    tar_path = here / "megamoe_src.tar.gz"
    remote_py = here / "remote_build_256.py"

    unpack_cmd = (
        f"set -euo pipefail; "
        f"mkdir -p {SFS_WS}/repos {SFS_WS}/runs {TMP_ROOT}/build {TMP_ROOT}/pycache {TMP_ROOT}/jit_cache {TMP_ROOT}/runtime_logs; "
        f"STG={SFS_WS}/repos/DeepGEMM-Ascend.stg.$$; "
        f"rm -rf \"$STG\" && mkdir -p \"$STG\"; "
        f"tar -xzf - -C \"$STG\"; "
        f"if [ -d {REPO_DIR}/.build ]; then cp -a {REPO_DIR}/.build \"$STG/\"; fi; "
        f"OLD={SFS_WS}/repos/DeepGEMM-Ascend.old.$$; "
        f"if [ -d {REPO_DIR} ]; then mv {REPO_DIR} \"$OLD\"; fi; "
        f"mv \"$STG\" {REPO_DIR}; "
        f"rm -rf \"$OLD\"; "
        f"echo UNPACK_OK"
    )
    with open(tar_path, "rb") as f:
        p1 = subprocess.run(
            ssh_base(key) + [unpack_cmd],
            stdin=f,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=120,
        )
    out1 = p1.stdout.decode("utf-8", "replace")
    err1 = p1.stderr.decode("utf-8", "replace")
    assert p1.returncode == 0 and "UNPACK_OK" in out1, f"unpack failed rc={p1.returncode} out={out1[-400:]} err={err1[-400:]}"

    with open(remote_py, "rb") as f:
        p2 = subprocess.run(
            ssh_base(key) + ["python3 -"],
            stdin=f,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=340,
        )
    lines = [ln for ln in p2.stdout.splitlines() if ln.strip().startswith("{")]
    assert lines, f"no json rc={p2.returncode} out={p2.stdout[-500:]} err={p2.stderr[-500:]}"
    res = json.loads(lines[-1])
    print(json.dumps(res, ensure_ascii=False))
    if not res.get("build_ok"):
        sys.exit(1)


if __name__ == "__main__":
    main()
