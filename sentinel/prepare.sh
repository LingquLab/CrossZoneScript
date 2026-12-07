#!/usr/bin/env bash
# 在独立目录构建公共 Host/UniTest，并分别生成基线和候选 Sentinel；本阶段不启动 NPU。
set -eo pipefail
root=$1
candidate=$2
baseline=$3
cd "$root"
mkdir candidate-source baseline-source
tar -xf candidate.tar -C candidate-source
tar -xf baseline.tar -C baseline-source
for source in candidate-source baseline-source; do
    for dependency in spdlog picojson; do
        tar -xf "$dependency.tar" -C "$source/3rdparty/$dependency"
    done
done
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export ASCEND_HOME_PATH=${ASCEND_HOME_PATH:-/usr/local/Ascend/ascend-toolkit/latest}
export ASCEND_DRIVER_PATH=${ASCEND_DRIVER_PATH:-/usr/local/Ascend/driver}
export TILEXR_SOC_NAME=Ascend950
if [[ ! -d "$ASCEND_DRIVER_PATH/kernel/inc" && -d "$ASCEND_HOME_PATH/aarch64-linux/include/driver" ]]; then
    mkdir -p driver-shim/kernel driver-shim/lib64
    ln -s "$ASCEND_HOME_PATH/aarch64-linux/include/driver" driver-shim/kernel/inc
    for name in driver common; do
        if [[ -d "$ASCEND_DRIVER_PATH/lib64/$name" ]]; then
            ln -s "$ASCEND_DRIVER_PATH/lib64/$name" "driver-shim/lib64/$name"
        fi
    done
    export ASCEND_DRIVER_PATH="$root/driver-shim"
fi
stage=candidate_configure
trap 'rc=$?; if ((rc)); then printf "stage=%s exit=%s root=%s\n" "$stage" "$rc" "$root"; fi' EXIT
common=(-DTILEXR_BUILD_COLLECTIVES=ON -DTILEXR_BUILD_EP=OFF
    -DTILEXR_COLLECTIVES_SOC_TYPE=Ascend950 -DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950
    -DTILEXR_COLLECTIVES_ENABLE_PROFILING=OFF -DCMAKE_BUILD_TYPE=Release)
nice -n 15 cmake -S candidate-source -B candidate-build "${common[@]}" \
    -DTILEXR_BUILD_UNITEST=ON -DTILEXR_BUILD_TESTS=ON -DBUILD_TESTING=ON \
    -DCMAKE_INSTALL_PREFIX="$root/candidate-install" >candidate-configure.log 2>&1
stage=candidate_build
nice -n 15 cmake --build candidate-build --parallel 2 >candidate-build.log 2>&1
stage=candidate_install
cmake --install candidate-build >candidate-install.log 2>&1
stage=baseline_configure
nice -n 15 cmake -S baseline-source -B baseline-build "${common[@]}" \
    -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_TESTS=OFF -DBUILD_TESTING=OFF \
    >baseline-configure.log 2>&1
stage=baseline_kernel
nice -n 15 cmake --build baseline-build --target tilexr_alltoall_mem_sentinel_kernel \
    --parallel 2 >baseline-build.log 2>&1
cp -a candidate-install baseline-install
candidate_kernel=$(find candidate-install -name tilexr_alltoall_mem_sentinel_kernel.o -type f)
test -n "$candidate_kernel"
relative=${candidate_kernel#candidate-install/}
cp baseline-build/src/collectives/tilexr_alltoall_mem_sentinel_kernel.o "baseline-install/$relative"
stage=manifest
python3 - "$candidate" "$baseline" <<'PY'
import hashlib
import json
from pathlib import Path
import sys

root = Path.cwd()
def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

files = {}
for name in ('candidate', 'baseline'):
    install = root / (name + '-install')
    kernels = list(install.rglob('tilexr_alltoall_mem_sentinel_kernel.o'))
    assert len(kernels) == 1
    files[name] = {'kernel': str(kernels[0]), 'kernel_sha256': sha(kernels[0])}
for filename in ('libtilexr-collectives.so', 'libtile-comm.so', 'tilexr_unitest_worker'):
    paths = [next((root / (name + '-install')).rglob(filename)) for name in ('candidate', 'baseline')]
    assert sha(paths[0]) == sha(paths[1])
assert files['candidate']['kernel_sha256'] != files['baseline']['kernel_sha256']
manifest = {'candidate_revision': sys.argv[1], 'baseline_revision': sys.argv[2],
            'host_build_revision': sys.argv[1], 'shared_host_and_worker': True,
            'root': str(root), 'files': files, 'npu_tests_started': False}
(root / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
print(json.dumps(manifest))
PY
