"""扩充 WRITE 测试的 hidden 范围，复用已经构建的 SDK 和设备 kernel。"""

from pathlib import Path
import json
import grouped_write_sweep as sweep
from deploy import remote_run


BASE_PIN = sweep.PIN
BASE_JOB = sweep.JOB
BASE_STAGE = sweep.SOURCE_STAGE
PIN = "11d914b73751c9594ad25b105b8fdc0a75320211"
JOB = BASE_JOB + "-expanded"
STAGE = Path.cwd() / "urma-64clos-write-expanded"
HIDDEN_SIZES = (2560, 3584, 7168, 8192, 10240)

BUILD = r'''
set -eo pipefail
umask 077
job=$1
base=$2
digest=$3
base_digest=$4
cd "$job"
stage=verify_base
trap 'rc=$?; printf "stage=%s exit=%s\n" "$stage" "$rc"; exit "$rc"' ERR
test "$(cat "$base/archive-sha256.txt")" = "$base_digest"
test -s "$base/build/urma_sgl/urma_coalesce_kernel.o"
test -d "$base/install"
if [[ -s archive-sha256.txt ]]; then
    test "$(cat archive-sha256.txt)" = "$digest"
    test -x build/urma_sgl/urma_bench
    cmp -s build/urma_sgl/urma_coalesce_kernel.o "$base/build/urma_sgl/urma_coalesce_kernel.o"
    printf 'built_existing\n'
    exit 0
fi
stage=archive_verify
printf '%s  source.tar.gz\n' "$digest" | sha256sum --check --status
if [[ ! -e source ]]; then
    stage=archive_extract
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
stage=host_configure
cmake -S source/tools/urma_coalesce_bench -B build/urma_sgl -DCMAKE_BUILD_TYPE=Release \
    -DASCEND_HOME_PATH="$ASCEND_HOME_PATH" -DTILEXR_INSTALL="$job/install" > host_configure.log 2>&1
cp "$base/build/urma_sgl/urma_coalesce_kernel.o" build/urma_sgl/urma_coalesce_kernel.o
stage=host_build
cmake --build build/urma_sgl --target urma_bench --parallel 8 > host_build.log 2>&1
stage=verify_artifacts
test -x build/urma_sgl/urma_bench
cmp -s build/urma_sgl/urma_coalesce_kernel.o "$base/build/urma_sgl/urma_coalesce_kernel.o"
printf '%s\n' "$digest" > archive-sha256.txt
printf 'built\n'
'''


def prepare_node(client, index, archive, digest, base_digest):
    rc, _, _ = remote_run(client, ["mkdir", "-p", "-m", "700", "--", JOB], 12)
    if rc:
        return {"exit": rc, "stage": "mkdir"}
    rc, _, _ = remote_run(client, ["test", "-s", JOB + "/archive-sha256.txt"], 12)
    if rc:
        with client.open_sftp() as sftp:
            sftp.get_channel().settimeout(40)
            sftp.put(str(archive), JOB + "/source.tar.gz")
    rc, out, err = remote_run(client, ["timeout", "--kill-after=10", "240", "flock", "-n", JOB + "/build.lock",
                                      "bash", "-c", BUILD, "build-expanded", JOB, BASE_JOB, digest, base_digest], 260)
    (STAGE / f"build-{index}.log").write_bytes(out + b"\n" + err)
    stage = out.decode(errors="replace").strip().splitlines()
    return {"exit": rc, "stage": stage[-1] if stage else "build"}


def prepare(hosts, secret):
    assert (BASE_STAGE / "source/.git/tilexr-pinned").read_text().strip() == BASE_PIN
    base_digest = sweep.runner.checksum(BASE_STAGE / "source.tar.gz")
    archive, digest = sweep.runner.bundle(hosts[0], lambda source, bootstrap: None)
    rows = [sweep.runner.execute(host, secret, prepare_node, index, archive, digest, base_digest)
            for index, host in enumerate(hosts)]
    print(json.dumps({"host_build": rows}, separators=(",", ":")), flush=True)
    return rows


if __name__ == "__main__":
    sweep.PIN, sweep.JOB, sweep.STAGE, sweep.HIDDEN_SIZES = PIN, JOB, STAGE, HIDDEN_SIZES
    raise SystemExit(sweep.main(prepare=prepare))
