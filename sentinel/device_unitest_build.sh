#!/usr/bin/env bash
# 在独立安装构建带 device Event 计时的 UniTest，复用原有 Host 库和 Sentinel 内核。
set -eo pipefail
root=$1
revision=$2
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export ASCEND_HOME_PATH=${ASCEND_HOME_PATH:-/usr/local/Ascend/ascend-toolkit/latest}
cd "$root"
source_dir="device-source-${revision:0:8}"
build_dir="device-build-${revision:0:8}"
install_dir="device-install-${revision:0:8}"
test ! -e "$source_dir"
test ! -e "$install_dir"
mkdir "$source_dir"
tar -xf "device-unitest-$revision.tar" -C "$source_dir"
mkdir -p "$source_dir/3rdparty"
cp -a candidate-source/3rdparty/picojson "$source_dir/3rdparty/"
cp -a candidate-install "$install_dir"
library=$(find "$root/candidate-install" -name libtile-comm.so -type f)
test -n "$library"
nice -n 15 cmake -S "$source_dir/tools/unitest" -B "$build_dir" \
    -DTILEXR_INSTALL_PREFIX="$root/candidate-install" \
    -DTILEXR_LIBRARY_DIR="$(dirname "$library")" \
    -DCMAKE_INSTALL_PREFIX="$root/$install_dir" -DCMAKE_BUILD_TYPE=Release >"$build_dir.configure.log" 2>&1
nice -n 15 cmake --build "$build_dir" --parallel 2 >"$build_dir.build.log" 2>&1
cmake --install "$build_dir" >"$build_dir.install.log" 2>&1
python3 - "$root" "$revision" "$install_dir" <<'PY'
import hashlib
import json
from pathlib import Path
import sys

root = Path(sys.argv[1])
install = root / sys.argv[3]
original = root / 'candidate-install'
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
for name in ('libtilexr-collectives.so', 'libtile-comm.so', 'tilexr_alltoall_mem_sentinel_kernel.o'):
    assert sha(next(install.rglob(name))) == sha(next(original.rglob(name)))
paths = {
    'worker': next(install.rglob('tilexr_unitest_worker')),
    'kernel': next(install.rglob('tilexr_alltoall_mem_sentinel_kernel.o')),
    'launcher': install / 'bin/tilexr-unitest',
}
controller = install / 'share/tilexr-unitest/controller'
for name in ('config.py', 'controller.py', 'metrics.py'):
    paths['controller_' + name] = controller / name
assert sha(paths['worker']) != sha(next(original.rglob('tilexr_unitest_worker')))
result = {'revision': sys.argv[2], 'original_candidate': 'df06465be776010e54add4ae13274900dbb2c3b4',
          'install': str(install),
          'kernel_sha256': sha(paths['kernel']), 'host_libraries_unchanged': True,
          'artifacts': {name: {'path': str(path), 'sha256': sha(path)} for name, path in paths.items()},
          'npu_tests_started': False}
manifest_path = root / 'hccl-compare/device-manifest.json'
if manifest_path.exists():
    previous = json.loads(manifest_path.read_text())
    (manifest_path.parent / ('device-manifest-' + previous['revision'] + '.json')).write_text(manifest_path.read_text())
manifest_path.write_text(json.dumps(result, indent=2) + '\n')
print(json.dumps(result))
PY
