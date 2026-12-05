set -eo pipefail
root=$1
digest=$2
exec 3>&1 >"$root/build.log" 2>&1
phase=extract
trap 'code=$?; printf "%s %s\n" "$phase" "$code" > "$root/build-status.txt"; exit "$code"' EXIT
printf '%s  %s\n' "$digest" "$root/bundle.tar" | sha256sum --check --status
mkdir -p "$root/archives" "$root/source" "$root/urma-source"
tar -xf "$root/bundle.tar" -C "$root/archives"
tar -xzf "$root/archives/source.tar.gz" -C "$root/source"
tar -xzf "$root/archives/urma.tar.gz" -C "$root/urma-source"
for dep in spdlog picojson; do
    mkdir -p "$root/urma-source/3rdparty/$dep"
    tar -xzf "$root/archives/$dep.tar.gz" -C "$root/urma-source/3rdparty/$dep"
done
source /usr/local/Ascend/cann-9.2.T101/set_env.sh
phase=urma-route-patch
python3 - "$root" <<'NORMALIZE'
from pathlib import Path
import sys
root = Path(sys.argv[1])
for path in (root/'urma-source/src/comm/udma/tilexr_udma_transport.cpp',
             root/'source/dispatch/dispatch-release/tests/hardware/urma-local-switched.patch'):
    path.write_bytes(path.read_bytes().replace(b'\r\n', b'\n'))
NORMALIZE
patch --batch --forward -d "$root/urma-source" -p1 < "$root/source/dispatch/dispatch-release/tests/hardware/urma-local-switched.patch"
phase=urma-configure
cmake -S "$root/urma-source" -B "$root/urma-build" -DCMAKE_BUILD_TYPE=Release \
    -DCMAKE_INSTALL_PREFIX="$root/urma-install" -DBUILD_TESTING=OFF \
    -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_EP=OFF -DTILEXR_BUILD_TESTS=OFF
phase=urma-build
cmake --build "$root/urma-build" -j8
phase=urma-install
cmake --install "$root/urma-build"
phase=benchmark-configure
deps=/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79
cmake -S "$root/source/dispatch/dispatch-release" -B "$root/dispatch-build" \
    -DUBX_EP_SIZE=16 -DBUILD_TESTING=OFF -DUBX_BUILD_HARDWARE_TESTS=ON \
    -DUBX_BUILD_EP16_FIRST_HOP=ON -DTILEXR_INSTALL="$deps/runtime-install" \
    -DTILEXR_URMA_INSTALL="$root/urma-install" -DUBX_BUILD_CLOCK_CALIBRATOR=ON \
    -DUBX_CLOCK_TILEXR_SOURCE="$deps/clock-source" -DUBX_CLOCK_TILEXR_INSTALL="$deps/clock-install"
phase=benchmark-build
cmake --build "$root/dispatch-build" --target ubx_ep16_first_hop ubx_clock_wait_kernel ubx_clock_calibrate -j8
phase=complete
printf '{"built":true}\n' >&3
