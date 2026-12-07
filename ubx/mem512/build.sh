set -eo pipefail
root=$1
digest=$2
exec 3>&1 >"$root/build.log" 2>&1
phase=extract
trap 'code=$?; printf "%s %s\n" "$phase" "$code" > "$root/build-status.txt"; exit "$code"' EXIT
printf '%s  %s\n' "$digest" "$root/bundle.tar" | sha256sum --check --status
mkdir -p "$root/archives" "$root/source"
tar -xf "$root/bundle.tar" -C "$root/archives"
tar -xzf "$root/archives/source.tar.gz" -C "$root/source"
cd "$root/source"
phase=host-limit
# 只扩展四卡组的主机端检查，发送内核与历史版本保持相同。
git apply --check "$root/archives/host-limit.patch"
git apply "$root/archives/host-limit.patch"
source /usr/local/Ascend/cann-9.2.T101/set_env.sh
deps=/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79
phase=configure
cmake -S "$root/source/dispatch/dispatch-release" -B "$root/dispatch-build" \
    -DCMAKE_BUILD_TYPE=Release -DUBX_EP_SIZE=16 -DBUILD_TESTING=OFF \
    -DUBX_BUILD_HARDWARE_TESTS=ON -DTILEXR_INSTALL="$deps/runtime-install" \
    -DUBX_BUILD_CLOCK_CALIBRATOR=ON -DUBX_CLOCK_TILEXR_SOURCE="$deps/clock-source" \
    -DUBX_CLOCK_TILEXR_INSTALL="$deps/clock-install"
phase=build
cmake --build "$root/dispatch-build" --target ubx_ep16_first_hop ubx_clock_wait_kernel ubx_clock_calibrate -j8
phase=complete
printf '{"built":true}\n' >&3
