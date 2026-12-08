#!/usr/bin/env bash
# 独立构建 Sentinel 打点安装和关闭打点的校验内核，保留既有安装与记录。
set -eo pipefail
root=$1
revision=$2
expected_off=${3:-}
merged_send=${4:-0}
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export ASCEND_HOME_PATH=${ASCEND_HOME_PATH:-/usr/local/Ascend/ascend-toolkit/latest}
export ASCEND_DRIVER_PATH=${ASCEND_DRIVER_PATH:-/usr/local/Ascend/driver}
export TILEXR_SOC_NAME=Ascend950
if [[ ! -d "$ASCEND_DRIVER_PATH/kernel/inc" ]]; then
    export ASCEND_DRIVER_PATH="$root/driver-shim"
fi
cd "$root"
task="sentinel-profile-${revision:0:8}"
test ! -e "$task"
mkdir -p "$task/source"
tar -xf "profile-source-$revision.tar" -C "$task/source"
for dependency in spdlog picojson; do
    cp -a "candidate-source/3rdparty/$dependency/." "$task/source/3rdparty/$dependency/"
done
common=(-DTILEXR_BUILD_COLLECTIVES=ON -DTILEXR_BUILD_EP=OFF
    -DTILEXR_COLLECTIVES_SOC_TYPE=Ascend950 -DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950
    -DTILEXR_BUILD_TESTS=OFF -DBUILD_TESTING=OFF -DCMAKE_BUILD_TYPE=Release)
nice -n 15 cmake -S "$task/source" -B "$task/build" "${common[@]}" \
    -DTILEXR_BUILD_UNITEST=ON -DTILEXR_COLLECTIVES_ENABLE_PROFILING=ON \
    -DCMAKE_INSTALL_PREFIX="$root/$task/install" >"$task/configure.log" 2>&1
nice -n 15 cmake --build "$task/build" --parallel 2 >"$task/build.log" 2>&1
cmake --install "$task/build" >"$task/install.log" 2>&1
nice -n 15 cmake -S "$task/source" -B "$task/off-build" "${common[@]}" \
    -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_COLLECTIVES_ENABLE_PROFILING=OFF >"$task/off-configure.log" 2>&1
nice -n 15 cmake --build "$task/off-build" --target tilexr_alltoall_mem_sentinel_kernel \
    --parallel 2 >"$task/off-build.log" 2>&1
python3 - "$root" "$revision" "$task" "$expected_off" "$merged_send" <<'PY'
import hashlib
import json
from pathlib import Path
import sys

root = Path(sys.argv[1])
task = root / sys.argv[3]
install = task / 'install'
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
off = task / 'off-build/src/collectives/tilexr_alltoall_mem_sentinel_kernel.o'
original = sys.argv[4] or json.loads((root / 'manifest.json').read_text())['files']['candidate']['kernel_sha256']
assert sha(off) == original, 'Profiling OFF kernel differs from the original tested kernel'
kernel = next(install.rglob('tilexr_alltoall_mem_sentinel_kernel.o'))
worker = next(install.rglob('tilexr_unitest_worker'))
mapping = install / 'share/tilexr/profiling/tilexr_alltoall_mem_sentinel.mapping.json'
assert sha(kernel) != original and mapping.is_file()
assert sys.argv[5] in ('0', '1')
result = {'revision': sys.argv[2], 'root': str(task), 'source': str(task / 'source'),
          'merged_tail_send': sys.argv[5] == '1', 'profile_off_kernel': str(off),
          'install': str(install), 'profile_off_byte_identical': True, 'profile_off_sha256': sha(off),
          'artifacts': {name: {'path': str(path), 'sha256': sha(path)}
                        for name, path in [('kernel', kernel), ('worker', worker), ('mapping', mapping)]},
          'npu_tests_started': False}
(task / 'manifest.json').write_text(json.dumps(result, indent=2) + '\n')
print(json.dumps(result))
PY
