"""Stage and build one pinned TileXR revision on the two green test hosts."""
import concurrent.futures
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

REVISION = "e20a1fde39caac4100d35ff5a9cb915557abd13c"
SOURCE = "https://github.com/LingquLab/TileXR.git"
BRANCH = "refs/heads/codex/alltoall-mem-16p-32kib"
REPO = Path("D:/workspace/TileXR")
WORKTREE = REPO / ".worktrees" / "sentinel-e20a1fde"
KEY = Path("C:/Users/h30059441/public_huabei3_fp8.pem")
HOST = "ma-user@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com"
ROOT = "/home/ma-user/work/h30059441/tilexr-sentinel-e20a1fde"
OPTIONS = ["-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no",
           "-o", "UserKnownHostsFile=NUL", "-o", "IdentitiesOnly=yes",
           "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=5",
           "-o", "ServerAliveCountMax=2", "-i", str(KEY)]

def run(command, *, cwd=None, stdin=None, timeout=75):
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never")
    return subprocess.run(command, cwd=cwd, input=stdin, capture_output=True, env=env,
                          timeout=timeout, check=True).stdout

def ssh(port, command, *, stdin=None, timeout=75):
    return run(["ssh", *OPTIONS, "-p", str(port), HOST, command], stdin=stdin, timeout=timeout)

def prepare(port, archive):
    stage = "remote_directory"
    try:
        ssh(port, f"mkdir -p {ROOT}", timeout=20)
        stage = "upload"
        run(["scp", *OPTIONS, "-P", str(port), archive.name, f"{HOST}:{ROOT}/source.tar"],
            cwd=archive.parent, timeout=180)
        stage = "build"
        output = ssh(port, f"cd {ROOT} && bash -s", stdin=BUILD, timeout=400).decode(errors="replace")
        if "BUILD_OK" not in output.splitlines():
            messages = [line for line in output.splitlines() if line.startswith("STAGE=")]
            return f"port={port} {messages[-1] if messages else 'STAGE=unknown'}", False
        return f"port={port} BUILD_OK", True
    except (OSError, subprocess.SubprocessError):
        return f"port={port} STAGE={stage}", False

BUILD = rb'''
set -o pipefail
export LC_ALL=C
stage=extract
fail() { printf 'STAGE=%s\n' "$stage"; exit 0; }
mkdir -p src || fail
tar -xf source.tar -C src || fail
stage=toolkit
for candidate in "${ASCEND_HOME_PATH:-}/set_env.sh" /usr/local/Ascend/ascend-toolkit/set_env.sh /usr/local/Ascend/ascend-toolkit/latest/set_env.sh /usr/local/Ascend/cann/set_env.sh /home/pkg/b070/cann-9.2.0/set_env.sh; do
  if test -f "$candidate"; then env_script=$candidate; break; fi
done
test -n "$env_script" || fail
source "$env_script" > env.log 2>&1 || fail
export TILEXR_SOC_NAME=Ascend950
printf '%s\n' "$env_script" > toolkit.path
stage=configure
timeout -k 4s 30s cmake -S src -B build -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$PWD/install" -DTILEXR_BUILD_COLLECTIVES=ON -DTILEXR_BUILD_UNITEST=ON -DBUILD_TESTING=OFF > configure.log 2>&1 || fail
stage=compile
timeout -k 4s 290s cmake --build build -j8 > build.log 2>&1 || fail
stage=install
timeout -k 4s 20s cmake --install build > install.log 2>&1 || fail
test -x install/bin/tilexr-unitest || fail
printf 'BUILD_OK\n'
'''

def main():
    stage = "fetch"
    try:
        run(["git", "-C", str(REPO), "fetch", "--no-tags", "--no-recurse-submodules", SOURCE, BRANCH], timeout=90)
        fetched = run(["git", "-C", str(REPO), "rev-parse", "FETCH_HEAD"]).decode().strip()
        if fetched != REVISION:
            raise RuntimeError("unexpected fetched revision")
        stage = "worktree"
        if not WORKTREE.exists():
            run(["git", "-C", str(REPO), "worktree", "add", "--detach", str(WORKTREE), REVISION], timeout=90)
        head = run(["git", "-C", str(WORKTREE), "rev-parse", "HEAD"]).decode().strip()
        if head != REVISION:
            raise RuntimeError("unexpected revision")
        stage = "dependencies"
        deps = ("3rdparty/spdlog", "3rdparty/picojson")
        run(["git", "submodule", "update", "--init", "--", *deps], cwd=WORKTREE, timeout=150)
        stage = "archive"
        with tempfile.TemporaryDirectory(prefix="tilexr-sentinel-") as tmp:
            archive = Path(tmp) / "source.tar"
            run(["git", "archive", "--format=tar", f"--output={archive}", REVISION], cwd=WORKTREE, timeout=65)
            with tarfile.open(archive, "a") as tar:
                for dep in deps:
                    tar.add(WORKTREE / dep, arcname=dep, filter=lambda item: item if Path(item.name).name != ".git" else None)
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(lambda port: prepare(port, archive), (30138, 31414)))
            print(f"revision={head}")
            for msg, _ in results:
                print(msg)
            return 0 if all(ok for _, ok in results) else 1
    except (OSError, subprocess.SubprocessError, RuntimeError):
        print(f"STAGE={stage}")
        return 1

if __name__ == "__main__":
    sys.exit(main())
