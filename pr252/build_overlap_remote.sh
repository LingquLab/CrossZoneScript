#!/usr/bin/env bash
# Build a pinned scheduling experiment and use identical after-Arm timing probes.
set -euo pipefail
cd /home/ma-user/work/pr252-b12d6fac/ma-0
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export TILEXR_SOC_NAME=Ascend950DT ARCH=aarch64
export ASCEND_DRIVER_PATH="$PWD/driver-public"
test ! -e pipeline-overlap-source
mkdir pipeline-overlap-source
tar -xzf pipeline-overlap.tar.gz -C pipeline-overlap-source
tar -xzf dependencies.tar.gz -C pipeline-overlap-source
cmake -S pipeline-overlap-source -B pipeline-overlap-build -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_INSTALL_PREFIX="$PWD/pipeline-overlap-install" -DASCEND_HOME_PATH="$ASCEND_HOME_PATH" \
  -DASCEND_DRIVER_PATH="$ASCEND_DRIVER_PATH" -DARCH=aarch64 -DTILEXR_BUILD_UNITEST=OFF \
  -DBUILD_TESTING=OFF -DTILEXR_BUILD_TESTS=OFF -DTILEXR_BUILD_MOONEP=ON \
  -DTILEXR_BUILD_CCU_DEVICE=ON -DTILEXR_CCU_ENABLE_DFX=OFF \
  -DTILEXR_MOONEP_DISPATCH_ENABLE_PROFILING=OFF > overlap-configure.log 2>&1
cmake --build pipeline-overlap-build --target tilexr-moonep-dispatch -j8 > overlap-build.log 2>&1
cmake --install pipeline-overlap-build/src/comm > overlap-install-comm.log 2>&1
cmake --install pipeline-overlap-build/src/moonep/dispatch > overlap-install-dispatch.log 2>&1
test ! -e pipeline-reference-install
ln -s "$PWD/candidate-install" pipeline-reference-install
cann="$ASCEND_HOME_PATH/aarch64-linux"
for variant in pipeline-reference pipeline-overlap; do
  c++ -std=c++14 -O2 -Ipipeline-overlap-source/src/moonep/dispatch/urma/host -Ipipeline-overlap-source/include \
    -I"$cann/include" -I"$cann/pkg_inc" -I"$cann/pkg_inc/runtime" \
    pipeline-overlap-source/tests/moonep/integration/dispatch_ccu_fullmesh.cpp \
    -L"$variant-install/lib" -L"$variant-install/lib64" -L"$cann/lib64" \
    -Wl,-rpath-link,"$cann/lib64" -Wl,-rpath-link,"$PWD/$variant-install/lib" \
    -Wl,-rpath-link,"$PWD/$variant-install/lib64" -ltilexr-moonep-dispatch -ltile-comm \
    -lascendcl -lruntime -ldl -pthread -o "$variant-probe" > "$variant-probe-build.log" 2>&1
done
echo OVERLAP_BUILD_PASS
