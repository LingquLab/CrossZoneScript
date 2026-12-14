# Build a pinned runtime and selected operator/probe/suite targets; never launch kernels.
set -eo pipefail
root=$1
revision=$2
digest=$3
deps=$4
qualification=${5-/root/ubx-hccl-qualification/839f2fe249db2e7dab67/record.json}
build_mode=${6-full}
tail_diagnostics=${7-OFF}
sq_diagnostics=${8-OFF}
clock_source=${9-"$deps/clock-source"}
clock_install=${10-"$deps/clock-install"}
requested_cann_env=${11-}
source_kind=${12-tilexr}
runtime_revision=${13-"$revision"}
[[ "$source_kind" = tilexr || "$source_kind" = ubx ]]
[[ "$sq_diagnostics" = ON || "$sq_diagnostics" = OFF ]]
[[ "$tail_diagnostics" = ON || "$tail_diagnostics" = OFF ]]
exec 3>&1 >"$root/build.log" 2>&1
phase=extract
trap 'code=$?; printf "%s %s\n" "$phase" "$code" > "$root/build-status.txt"; exit "$code"' EXIT
printf '%s  %s\n' "$digest" "$root/bundle.tar" | sha256sum --check --status
mkdir -p "$root/archives" "$root/source"
tar -xf "$root/bundle.tar" -C "$root/archives"
python3 - "$root/archives/source.tar.gz" "$revision" <<'PY'
import sys,tarfile
with tarfile.open(sys.argv[1]) as a:assert a.pax_headers['comment']==sys.argv[2]
PY
tar -xzf "$root/archives/source.tar.gz" -C "$root/source"
runtime_source="$root/source"
if [ "$source_kind" = ubx ]; then
 runtime_source="$root/source/third_party/TileXR"
 python3 - "$root/archives/runtime.tar.gz" "$runtime_revision" <<'RUNTIME_SOURCE'
import sys,tarfile
with tarfile.open(sys.argv[1]) as a:assert a.pax_headers['comment']==sys.argv[2]
RUNTIME_SOURCE
 mkdir -p "$runtime_source"
 tar -xzf "$root/archives/runtime.tar.gz" -C "$runtime_source"
fi
for name in spdlog picojson; do
 mkdir -p "$runtime_source/3rdparty/$name"
 tar -xzf "$root/archives/$name.tar.gz" -C "$runtime_source/3rdparty/$name"
done
printf '%s\n' "$runtime_revision" > "$root/build-runtime-revision"
printf '%s\n' "$source_kind" > "$root/build-source-kind"
phase=prerequisites
cann_env=
for candidate in "$requested_cann_env" /usr/local/Ascend/cann-9.2.T101/set_env.sh /usr/local/Ascend/cann/set_env.sh /usr/local/Ascend/ascend-toolkit/set_env.sh /usr/local/Ascend/ascend-toolkit/latest/set_env.sh; do
 if [ -f "$candidate" ]; then cann_env=$candidate; break; fi
done
test -n "$cann_env"
source "$cann_env"
printf 'CANN environment %s, ASCEND_HOME_PATH=%s\n' "$cann_env" "$ASCEND_HOME_PATH"
# A build uses no NPU; a new host may still be locating its qualification.
# The test runner must require a matching retained record before any NPU launch.
if [ -n "$qualification" ]; then test -s "$qualification"; fi
if [ "$build_mode" = full ] || [ "$build_mode" = nda-probe ] || [ "$build_mode" = operator-clock-test ]; then
 test -s "$clock_source/.ubx-clock-revision"
 test -s "$clock_install/include/tilexr_straggler.h"
fi
phase=runtime-configure
cmake -S "$runtime_source" -B "$root/runtime-build" -DCMAKE_BUILD_TYPE=Release \
 -DBUILD_TESTING=OFF -DTILEXR_BUILD_TESTS=OFF -DTILEXR_BUILD_UNITEST=OFF \
 -DTILEXR_BUILD_COLLECTIVES=OFF -DTILEXR_BUILD_EP=OFF -DTILEXR_BUILD_DIAGNOSTICS=OFF \
 -DCMAKE_INSTALL_PREFIX="$root/runtime-install"
phase=runtime-build
cmake --build "$root/runtime-build" -j8
cmake --install "$root/runtime-build"
if [ "$build_mode" = runtime ]; then
 printf '%s\n' "$revision" > "$root/build-revision"
 printf '%s\n' "$build_mode" > "$root/build-mode"
 printf '%s\n' "$tail_diagnostics" > "$root/build-tail-diagnostics"
 phase=complete
 printf '{"built":true}\n' >&3
 exit 0
fi
phase=dispatch-configure
probe_options=()
if [ "$build_mode" = nda-probe ]; then probe_options=(-DUBX_BUILD_NDA_PROBE=ON); fi
clock_options=(-DUBX_BUILD_CLOCK_CALIBRATOR=OFF)
hardware_tests=ON
if [ "$build_mode" = operator ]; then hardware_tests=OFF; fi
if [ "$build_mode" = full ] || [ "$build_mode" = nda-probe ] || [ "$build_mode" = operator-clock-test ]; then
 clock_options=(-DUBX_BUILD_CLOCK_CALIBRATOR=ON
  -DUBX_CLOCK_TILEXR_SOURCE="$clock_source" -DUBX_CLOCK_TILEXR_INSTALL="$clock_install")
fi
cmake -S "$root/source/dispatch/dispatch-release" -B "$root/dispatch-build" \
 -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF -DUBX_EP_SIZE=16 -DUBX_BUILD_HARDWARE_TESTS="$hardware_tests" \
 -DTILEXR_INSTALL="$root/runtime-install" -DUBX_EP16_EARLY_CQ_DIAGNOSTICS=OFF -DUBX_EP16_CQ_OBSERVER_DIAGNOSTICS=ON -DUBX_EP16_TAIL_DIAGNOSTICS="$tail_diagnostics" -DUBX_EP16_SQ_DIAGNOSTICS="$sq_diagnostics" "${clock_options[@]}" "${probe_options[@]}"
phase=dispatch-build
if [ "$build_mode" = operator ] || [ "$build_mode" = operator-test ] || [ "$build_mode" = operator-clock-test ]; then
 operator_targets=(ubx_operator_head_kernel ubx_dispatch_host)
 if [ "$build_mode" != operator ]; then operator_targets+=(ubx_operator_full_test); fi
 if [ "$build_mode" = operator-clock-test ]; then operator_targets+=(ubx_clock_calibrate ubx_clock_wait_kernel); fi
 cmake --build "$root/dispatch-build" --target "${operator_targets[@]}" -j8
 phase=operator-artifacts
 readelf --wide --symbols "$root/dispatch-build/ubx_operator_head.o" | grep -w ubx_operator_full > "$root/operator-full-symbol.txt"
 nm -D --defined-only "$root/dispatch-build/libubx_dispatch_host.so" | grep -w ubxOperatorFullLaunch > "$root/operator-full-host-symbol.txt"
elif [ "$build_mode" = dual-test ]; then
 cmake --build "$root/dispatch-build" --target ubx_prefilled_dual -j8
elif [ "$build_mode" = nda-probe ]; then
 cmake --build "$root/dispatch-build" --target ubx_nda_length_probe ubx_clock_calibrate ubx_clock_wait_kernel -j8
elif [ "$build_mode" = full ]; then
 cmake --build "$root/dispatch-build" -j8
 phase=fixtures
 python3 "$root/source/dispatch/dispatch-release/testcase/generate_cases.py" --mode ep16 --output "$root/fixtures"
else
 cmake --build "$root/dispatch-build" --target ubx_dispatch_ep16_urma_sge_probe ubx_dispatch_hardware_ep16 -j8
 phase=fixtures
 python3 "$root/source/dispatch/dispatch-release/testcase/generate_cases.py" --mode ep16 --output "$root/fixtures"
fi
printf '%s\n' "$revision" > "$root/build-revision"
printf '%s\n' "$build_mode" > "$root/build-mode"
printf '%s\n' "$tail_diagnostics" > "$root/build-tail-diagnostics"
printf '%s\n' "$sq_diagnostics" > "$root/build-sq-diagnostics"
phase=complete
printf '{"built":true}\n' >&3

printf "ON\n" > "$root/build-cq-observer-diagnostics"
