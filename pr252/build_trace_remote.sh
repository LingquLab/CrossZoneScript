#!/usr/bin/env bash
# Build the frozen candidate with existing profiling markers into separate paths.
set -euo pipefail
cd /home/ma-user/work/pr252-b12d6fac/ma-0
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export TILEXR_SOC_NAME=Ascend950DT ARCH=aarch64
export ASCEND_DRIVER_PATH="$PWD/driver-public"
cmake -S candidate-source -B candidate-trace-build -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_INSTALL_PREFIX="$PWD/candidate-trace-install" -DASCEND_HOME_PATH="$ASCEND_HOME_PATH" \
  -DASCEND_DRIVER_PATH="$ASCEND_DRIVER_PATH" -DARCH=aarch64 -DTILEXR_BUILD_UNITEST=OFF \
  -DBUILD_TESTING=OFF -DTILEXR_BUILD_TESTS=OFF -DTILEXR_BUILD_MOONEP=ON \
  -DTILEXR_BUILD_CCU_DEVICE=ON -DTILEXR_CCU_ENABLE_DFX=OFF \
  -DTILEXR_MOONEP_DISPATCH_ENABLE_PROFILING=ON > trace-configure.log 2>&1
cmake --build candidate-trace-build --target tilexr-moonep-dispatch -j8 > trace-build.log 2>&1
cmake --install candidate-trace-build/src/comm > trace-install-comm.log 2>&1
cmake --install candidate-trace-build/src/moonep/dispatch > trace-install-dispatch.log 2>&1
cann="$ASCEND_HOME_PATH/aarch64-linux"
c++ -std=c++14 -O2 -Icandidate-source/src/moonep/dispatch/urma/host -Icandidate-source/include \
  -I"$cann/include" -I"$cann/pkg_inc" -I"$cann/pkg_inc/runtime" \
  candidate-source/tests/moonep/integration/dispatch_ccu_fullmesh.cpp \
  -Lcandidate-trace-install/lib -Lcandidate-trace-install/lib64 -L"$cann/lib64" \
  -Wl,-rpath-link,"$cann/lib64" -Wl,-rpath-link,"$PWD/candidate-trace-install/lib" \
  -Wl,-rpath-link,"$PWD/candidate-trace-install/lib64" -ltilexr-moonep-dispatch -ltile-comm \
  -lascendcl -lruntime -ldl -pthread -o candidate-trace-probe > trace-probe-build.log 2>&1
echo TRACE_BUILD_PASS
