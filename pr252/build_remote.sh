#!/usr/bin/env bash
set -euo pipefail
cd /home/ma-user/work/pr252-b12d6fac/ma-2
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export TILEXR_SOC_NAME=Ascend950DT ASCEND_DRIVER_PATH=/usr/local/Ascend/driver
export ARCH=aarch64
for variant in baseline candidate; do
  test ! -e "$variant-source"
  mkdir "$variant-source"
  tar -xzf "$variant.tar.gz" -C "$variant-source"
  tar -xzf dependencies.tar.gz -C "$variant-source"
  if ! cmake -S "$variant-source" -B "$variant-build" -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_INSTALL_PREFIX="$PWD/$variant-install" -DASCEND_HOME_PATH="$ASCEND_HOME_PATH" \
    -DASCEND_DRIVER_PATH="$ASCEND_DRIVER_PATH" -DARCH=aarch64 -DTILEXR_BUILD_UNITEST=OFF \
    -DBUILD_TESTING=OFF -DTILEXR_BUILD_TESTS=OFF -DTILEXR_BUILD_MOONEP=ON \
    -DTILEXR_BUILD_CCU_DEVICE=ON -DTILEXR_CCU_ENABLE_DFX=OFF \
    -DTILEXR_MOONEP_DISPATCH_ENABLE_PROFILING=OFF > "$variant-configure.log" 2>&1; then
    tail -n 45 "$variant-configure.log"; exit 1
  fi
  if ! cmake --build "$variant-build" --target tilexr-moonep-dispatch -j8 > "$variant-build.log" 2>&1; then
    tail -n 65 "$variant-build.log"; exit 1
  fi
  cmake --install "$variant-build/src/comm" > "$variant-install-comm.log" 2>&1
  cmake --install "$variant-build/src/moonep/dispatch" > "$variant-install-dispatch.log" 2>&1
  cann="$ASCEND_HOME_PATH/aarch64-linux"
  if ! c++ -std=c++14 -O2 -I"$variant-source/src/moonep/dispatch/urma/host" -I"$variant-source/include" \
    -I"$cann/include" -I"$cann/pkg_inc" -I"$cann/pkg_inc/runtime" \
    "$variant-source/tests/moonep/integration/dispatch_ccu_fullmesh.cpp" \
    -L"$variant-install/lib" -L"$variant-install/lib64" -L"$cann/lib64" \
    -Wl,-rpath-link,"$cann/lib64" -Wl,-rpath-link,"$variant-install/lib" \
    -Wl,-rpath-link,"$variant-install/lib64" -ltilexr-moonep-dispatch -ltile-comm \
    -lascendcl -lruntime -ldl -pthread -o "$variant-probe" > "$variant-probe-build.log" 2>&1; then
    tail -n 45 "$variant-probe-build.log"; exit 1
  fi
  printf 'BUILD_PASS %s\n' "$variant"
done
python3 - <<'PY'
from pathlib import Path
import hashlib,json
root=Path.cwd();files={}
for variant in ('baseline','candidate'):
 for pattern in (variant+'-probe',variant+'-install/lib*/libtile*.so*',variant+'-install/lib*/tilexr/kernels/*dispatch*urma*.o'):
  for p in root.glob(pattern):
   if p.is_file():files[str(p.relative_to(root))]=hashlib.sha256(p.read_bytes()).hexdigest()
(root/'build-manifest.json').write_text(json.dumps(files,indent=2))
print('FROZEN_ARTIFACTS',len(files))
PY
