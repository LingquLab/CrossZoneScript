#!/usr/bin/env bash
# 构建候选 OFF/ON 内核；A/B 安装复用同一份已验证 Host 和 UniTest，仅替换候选内核。
set -eo pipefail
root=$1
revision=$2
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export ASCEND_HOME_PATH=${ASCEND_HOME_PATH:-/usr/local/Ascend/ascend-toolkit/latest}
export ASCEND_DRIVER_PATH=${ASCEND_DRIVER_PATH:-/usr/local/Ascend/driver}
export TILEXR_SOC_NAME=Ascend950
if [[ ! -d "$ASCEND_DRIVER_PATH/kernel/inc" ]]; then
    export ASCEND_DRIVER_PATH="$root/driver-shim"
fi
task="$root/sentinel-optimize-${revision:0:8}"
test ! -e "$task"
mkdir -p "$task/source"
tar -xf "$root/optimize-source-$revision.tar" -C "$task/source"
for dependency in spdlog picojson; do
    cp -a "$root/candidate-source/3rdparty/$dependency/." "$task/source/3rdparty/$dependency/"
done
common=(-DTILEXR_BUILD_COLLECTIVES=ON -DTILEXR_BUILD_EP=OFF
    -DTILEXR_COLLECTIVES_SOC_TYPE=Ascend950 -DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950
    -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_TESTS=OFF -DBUILD_TESTING=OFF -DCMAKE_BUILD_TYPE=Release)
for profile in OFF ON; do
    nice -n 15 cmake -S "$task/source" -B "$task/build-$profile" "${common[@]}" \
        -DTILEXR_COLLECTIVES_ENABLE_PROFILING="$profile" >"$task/configure-$profile.log" 2>&1
    nice -n 15 cmake --build "$task/build-$profile" --target tilexr_alltoall_mem_sentinel_kernel \
        --parallel 2 >"$task/build-$profile.log" 2>&1
done
python3 - "$root" "$task" "$revision" <<'PY'
import hashlib
import json
from pathlib import Path
import shutil
import sys

root, task = map(Path, sys.argv[1:3])
sha = lambda path: hashlib.sha256(path.read_bytes()).hexdigest()
device = json.loads((root / 'hccl-compare/device-manifest.json').read_text())
original = Path(device['install'])
assert device['kernel_sha256'] == '28851ec316b61bbb120f398722d09aa298c6a81c97b9fdb256d82581e1ee907e'
for artifact in device['artifacts'].values():
    assert sha(Path(artifact['path'])) == artifact['sha256']
files = {}
for engine in ('baseline', 'candidate'):
    install = task / (engine + '-install')
    shutil.copytree(original, install, symlinks=True)
    kernel = next(install.rglob('tilexr_alltoall_mem_sentinel_kernel.o'))
    if engine == 'candidate':
        shutil.copyfile(task / 'build-OFF/src/collectives/tilexr_alltoall_mem_sentinel_kernel.o', kernel)
    files[engine] = {'install': str(install), 'kernel': str(kernel), 'kernel_sha256': sha(kernel)}
assert files['baseline']['kernel_sha256'] == device['kernel_sha256']
assert files['candidate']['kernel_sha256'] != files['baseline']['kernel_sha256']
for name in ('tilexr_unitest_worker', 'libtile-comm.so', 'libtilexr-collectives.so'):
    assert sha(next((task / 'candidate-install').rglob(name))) == sha(next((task / 'baseline-install').rglob(name)))
result = {'revision': sys.argv[3], 'baseline_kernel_revision': 'df06465be776010e54add4ae13274900dbb2c3b4',
          'root': str(task), 'files': files, 'shared_host_and_worker': True,
          'worker_sha256': sha(next(original.rglob('tilexr_unitest_worker'))),
          'profile_on_kernel_sha256': sha(task / 'build-ON/src/collectives/tilexr_alltoall_mem_sentinel_kernel.o'),
          'npu_tests_started': False}
(task / 'manifest.json').write_text(json.dumps(result, indent=2) + '\n')
print(json.dumps(result))
PY
