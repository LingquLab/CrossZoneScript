#!/usr/bin/env bash
set -euo pipefail
bind=$1
image=$2
phase=$3
revision=$4
cd "$bind"
tar -xf memory/source.tar
for dependency in spdlog picojson; do
    tar -xf "$dependency.tar" -C "source/3rdparty/$dependency"
done
name="tilexr-unified-${phase}-${bind##*.}"
if [[ "$phase" == memory ]]; then
    cp memory/source-lock.json source-lock.json
    bash source/tools/collectives/memory_sst/accept-host.sh "$bind" "$name" "$image" >matrix.log 2>&1
    python3 - "$revision" <<'PY'
import json
import sys
from pathlib import Path

revision = sys.argv[1]
rows = json.loads(Path("results/acceptance.json").read_text())
assert len(rows) == 14 and all(row["revision"] == revision for row in rows.values())
assert Path("container-cleanup.log").read_text().count("CONTAINER_REMOVED") == 1
print(json.dumps(dict(phase="memory", revision=revision, passed=len(rows),
    cases={name: dict(ranks=len(row["checked_ranks"]), simulated_us=row["simulated_us"])
           for name, row in rows.items()})))
PY
    exit
fi
container=$(docker run -dt --name "$name" --runtime=ascend --network none \
    --ipc=shareable --shm-size=4g --ulimit nofile=524288:524288 \
    --mount "type=bind,src=$bind,dst=/work" "$image" bash -l)
cleanup() {
    docker rm -f "$container" >container-cleanup.log 2>&1
}
trap cleanup EXIT
test "$(docker inspect --format '{{.Id}} {{.Image}}' "$container")" = "$container $image"
mkdir receipts
docker exec -i "$container" bash -s -- >receipts/urma-build.log 2>&1 <<'BUILD'
set -eo pipefail
cd /work
source /opt/sim/cann-env.sh
export ASCEND_HOME_PATH=/opt/sim/Ascend/cann-9.1.0
export ASCEND_DRIVER_PATH=/usr/local/Ascend/driver TILEXR_SOC_NAME=Ascend950
toolchain="$ASCEND_HOME_PATH/tools/bisheng_compiler/bin"
"$toolchain/bisheng" --version >receipts/compiler.log
cmake -S source -B build -DTILEXR_BUILD_COLLECTIVES=ON \
    -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_EP=OFF -DBUILD_TESTING=OFF \
    -DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950 -DTILEXR_COLLECTIVES_SOC_TYPE=Ascend950 \
    -DTILEXR_COLLECTIVES_ENABLE_PROFILING=OFF -DBISHENG_EXECUTABLE="$toolchain/bisheng" \
    -DTILEXR_MOONEP_CCE_LINKER="$toolchain/ld.lld" >receipts/configure.log 2>&1
cmake --build build --target tilexr_alltoall_sst_artifacts --parallel 4 --verbose >receipts/build.log 2>&1
cmake --build build --target tilexr_alltoall_a5_kernel tilexr_alltoall_a5_kernel_128 \
    tilexr_alltoall_urma_lr8_kernel --parallel 4 --verbose >receipts/native-build.log 2>&1
cmake --build build --target tilexr_alltoall_sst_profile_artifacts --parallel 4 --verbose \
    >receipts/profile-build.log 2>&1
BUILD
python3 - "$revision" <<'PY'
import json
import sys
from pathlib import Path

revision = sys.argv[1]
build = Path("build/src/collectives")
functional = list((build / "sst").glob("*.o"))
profiled = list((build / "sst").glob("*/*/*.o"))
native = list(build.glob("tilexr_alltoall*.o"))
assert (len(functional), len(profiled)) == (13, 10)
assert all(path.stat().st_size > 0 for path in [*functional, *profiled])
assert all((build / f"{entry}.o").stat().st_size > 0 for entry in
    ("tilexr_alltoall_a5_kernel", "tilexr_alltoall_a5_kernel_128", "tilexr_alltoall_urma_lr8_kernel"))
assert "-DTILEXR_ALLTOALL_SST=1" in Path("receipts/build.log").read_text()
assert "-DTILEXR_ALLTOALL_SST=1" not in Path("receipts/native-build.log").read_text()
print(json.dumps(dict(phase="urma-build", revision=revision,
    functional_objects=len(functional), profiled_objects=len(profiled), native_objects=3)))
PY
