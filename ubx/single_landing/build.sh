#!/usr/bin/env bash
# Build the pinned runtime, isolated clock helpers and the EP32 hardware entry.
set -eo pipefail
root=$1
cd "$root"
exec >setup.log 2>&1
trap 'printf "%s\n" "$stage" >last-stage' EXIT
stage=extract
for name in operator runtime clock spdlog picojson; do mkdir "$name"; tar -xzf "$name.tar.gz" -C "$name"; done
for name in runtime clock; do
    mkdir -p "$name/3rdparty/spdlog" "$name/3rdparty/picojson"
    cp -a spdlog/. "$name/3rdparty/spdlog/"
    cp -a picojson/. "$name/3rdparty/picojson/"
done
printf '%s\n' 3c7195b5fc8bc1584fcb05f891bc32d07e359dff >clock/.ubx-clock-revision
. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
stage=runtime-configure
cmake -S runtime -B runtime-build -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_RDMA=ON -DASCEND_DRIVER_PATH=/usr/local/Ascend/driver -DCMAKE_INSTALL_PREFIX="$root/runtime-install" >runtime-configure.log 2>&1
stage=runtime-build
cmake --build runtime-build -j4 >runtime-build.log 2>&1
cmake --install runtime-build >runtime-install.log 2>&1
stage=clock-configure
cmake -S clock -B clock-build -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_DIAGNOSTICS=ON -DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950PR -DTILEXR_BUILD_RDMA=ON -DASCEND_DRIVER_PATH=/usr/local/Ascend/driver -DCMAKE_INSTALL_PREFIX="$root/clock-install" >clock-configure.log 2>&1
stage=clock-build
cmake --build clock-build -j4 >clock-build.log 2>&1
cmake --install clock-build >clock-install.log 2>&1
stage=operator-configure
cmake -S operator/dispatch/dispatch-release -B build -DCMAKE_BUILD_TYPE=Release -DUBX_BUILD_ASCEND=ON -DUBX_BUILD_HARDWARE_TESTS=ON -DUBX_BUILD_CLOCK_CALIBRATOR=ON -DUBX_CLOCK_TILEXR_SOURCE="$root/clock" -DUBX_CLOCK_TILEXR_INSTALL="$root/clock-install" -DTILEXR_INSTALL="$root/runtime-install" >operator-configure.log 2>&1
stage=operator-build
cmake --build build -j4 >operator-build.log 2>&1
stage=complete
python3 - <<'PY'
import hashlib,json
from pathlib import Path
paths=[Path('build')/p for p in ('ubx_dispatch_hardware_ep32','ubx_dispatch_ep32.o','ubx_dispatch_round_barrier.o','libubx_dispatch_host.so','ubx_clock_calibrate','ubx_clock_wait.o')]
print(json.dumps({'artifacts':{str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}}))
PY
