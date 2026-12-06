"""并行在 8 台节点上构建 TileXR stage-merge 版 urma_bench（含设备 ELF），复用现有 SDK。"""

import argparse
from concurrent.futures import ThreadPoolExecutor
from ipaddress import IPv4Address
import json
import logging
from pathlib import Path
import sys
import time

import selected_matrix as runner
from deploy import password, remote_run


PIN = "eb1b5c1c30b6cd6cbdde2cf5d2e6e8b6e8bc3772"
BASE_JOB = "/var/tmp/tilexr-urma-64clos-pack-gated-68f83e1f-41def66"
JOB = "/var/tmp/tilexr-urma-stage-merge-84540107-eb1b5c1"
STAGE = Path.cwd() / "urma-stage-merge-build-eb1b5c1"

BUILD = r'''
set -eo pipefail
umask 077
job=$1
base=$2
digest=$3
cd "$job"
stage=verify_base
trap 'rc=$?; printf "stage=%s exit=%s\n" "$stage" "$rc"; exit "$rc"' ERR
test -s "$base/cann-path.txt"
test -d "$base/install"
if [[ -s archive-sha256.txt ]] && [[ "$(cat archive-sha256.txt)" = "$digest" ]]; then
    test -x build/urma_sgl/urma_bench
    test -s build/urma_sgl/urma_coalesce_kernel.o
    test -s source/tools/urma_coalesce_bench/run_stage_merge.py
    printf 'built_existing\n'
    exit 0
fi
stage=archive_verify
printf '%s  source.tar.gz\n' "$digest" | sha256sum --check --status
if [[ ! -s source-sha256.txt ]] || [[ "$(cat source-sha256.txt)" != "$digest" ]]; then
    stage=archive_extract
    rm -rf source
    tar -xzf source.tar.gz
    printf '%s\n' "$digest" > source-sha256.txt
fi
test "$(cat source-sha256.txt)" = "$digest"
stage=cann_setup
cp "$base/cann-path.txt" cann-path.txt
source "$(cat cann-path.txt)" > cann.log 2>&1
if [[ ! -e install ]]; then
    ln -s "$base/install" install
fi
test "$(readlink -f install)" = "$(readlink -f "$base/install")"
stage=configure
cmake -S source/tools/urma_coalesce_bench -B build/urma_sgl -DCMAKE_BUILD_TYPE=Release \
    -DASCEND_HOME_PATH="$ASCEND_HOME_PATH" -DTILEXR_INSTALL="$job/install" > configure.log 2>&1
stage=build
cmake --build build/urma_sgl --target urma_coalesce_device urma_bench --parallel 8 > build.log 2>&1
stage=verify_artifacts
test -x build/urma_sgl/urma_bench
test -s build/urma_sgl/urma_coalesce_kernel.o
test -s source/tools/urma_coalesce_bench/run_stage_merge.py
printf '%s\n' "$digest" > archive-sha256.txt
printf 'built\n'
'''


def prepare_node(client, index, archive, digest):
    rc, _, _ = remote_run(client, ["mkdir", "-p", "-m", "700", "--", JOB], 15)
    if rc:
        return {"exit": rc, "stage": "mkdir"}
    rc, _, _ = remote_run(
        client,
        ["bash", "-c", 'test -s "$1/archive-sha256.txt" && test "$(cat "$1/archive-sha256.txt")" = "$2"', "chk", JOB, digest],
        15,
    )
    if rc:
        with client.open_sftp() as sftp:
            sftp.get_channel().settimeout(60)
            sftp.put(str(archive), JOB + "/source.tar.gz")
    rc, out, err = remote_run(
        client,
        ["timeout", "--kill-after=10", "240", "flock", "-n", JOB + "/build.lock",
         "bash", "-c", BUILD, "build-stage-merge", JOB, BASE_JOB, digest],
        260,
    )
    (STAGE / f"build-{index}.log").write_bytes(out + b"\n" + err)
    lines = out.decode(errors="replace").strip().splitlines()
    return {"exit": rc, "stage": lines[-1] if lines else "build"}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--args-file", type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding="utf-8"))
    hosts = [str(IPv4Address(host)) for host in args["hosts"]]
    assert len(hosts) == len(set(hosts)) == 8
    logging.getLogger("paramiko").disabled = True
    logging.getLogger("paramiko.transport").disabled = True
    STAGE.mkdir(exist_ok=True)
    runner.PIN, runner.STAGE, runner.JOB = PIN, STAGE, JOB
    archive, digest = runner.bundle(hosts[0], lambda source, bootstrap: None)
    secret = password()
    t0 = time.monotonic()

    def build_one(index, host):
        last_err = None
        for attempt in range(1, 4):
            try:
                res = runner.execute(host, secret, prepare_node, index, archive, digest)
                if res.get("exit") == 0:
                    return res
                last_err = res
            except Exception as exc:
                last_err = {"exit": -1, "error": f"{type(exc).__name__}: {exc}", "attempt": attempt}
            if attempt < 3:
                time.sleep(2 * attempt)
        return last_err

    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = [pool.submit(build_one, index, host) for index, host in enumerate(hosts)]
        results = [job.result() for job in jobs]
    elapsed = round(time.monotonic() - t0, 2)
    summary = {
        "pin": PIN,
        "job": JOB,
        "digest": digest,
        "elapsed_s": elapsed,
        "built": sum(row.get("exit") == 0 for row in results),
        "nodes": [row.get("stage", row.get("error", "unknown")) for row in results],
    }
    if summary["built"] != len(hosts):
        print(json.dumps(summary, separators=(",", ":")), file=sys.stderr)
        return 1
    print(json.dumps(summary, separators=(",", ":")), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
