import json
import os
from pathlib import Path
import shutil
import subprocess
import time

JOB = "ma-job-438bc214-cfc9-4924-9c12-4203719058b2"
USER = "cbh"
SFS_WS = f"/mnt/sfsturbo/tilexr/workspaces/{USER}"
REPO_DIR = f"{SFS_WS}/repos/DeepGEMM-Ascend"
TMP_ROOT = f"/tmp/tilexr/{USER}/{JOB}"
SDK_PREFIX = "/mnt/sfsturbo/tilexr/workspaces/hapi-hzy/installs/tilexr-sdk"


def main():
    t0 = time.time()
    local_build = f"{TMP_ROOT}/build/pooled_full5_256"
    os.makedirs(local_build, exist_ok=True)
    build_cmd = (
        "set -euo pipefail; "
        "source /usr/local/Ascend/cann/set_env.sh 2>/dev/null || true; "
        "export ASCEND_HOME_PATH=/usr/local/Ascend/cann; "
        f"export TILEXR_PREFIX={SDK_PREFIX}; "
        "export POOLED_BLOCK_M=256; "
        "export POOLED_BLOCK_N=256; "
        f"bash {REPO_DIR}/tests/megamoe_pooled/run_full5_distributed.sh build {local_build}"
    )
    pb = subprocess.run(
        ["bash", "-c", build_cmd],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=300,
    )
    build_s = round(time.time() - t0, 2)
    build_ok = pb.returncode == 0
    published = []
    if build_ok:
        dst_dir = Path(REPO_DIR) / ".build" / "pooled_full5_256"
        dst_dir.mkdir(parents=True, exist_ok=True)
        for name in ("full5_distributed.o", "full5_distributed_profiled.o", "full5_distributed_host"):
            src = Path(local_build) / name
            tmp = dst_dir / f"{name}.tmp.{os.getpid()}"
            dst = dst_dir / name
            shutil.copy2(src, tmp)
            os.replace(tmp, dst)
            published.append((name, dst.stat().st_size))

    print(
        json.dumps(
            {
                "build_ok": build_ok,
                "build_rc": pb.returncode,
                "build_s": build_s,
                "published": published,
                "build_tail": pb.stdout[-2400:] if not build_ok else pb.stdout[-300:],
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
