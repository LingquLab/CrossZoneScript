# Build a pinned runtime and either the isolated SGE probe or the full clock-aligned suite.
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
for name in spdlog picojson; do
 mkdir -p "$root/source/3rdparty/$name"
 tar -xzf "$root/archives/$name.tar.gz" -C "$root/source/3rdparty/$name"
done
phase=prerequisites
cann_env=
for candidate in /usr/local/Ascend/cann-9.2.T101/set_env.sh /usr/local/Ascend/cann/set_env.sh /usr/local/Ascend/ascend-toolkit/set_env.sh /usr/local/Ascend/ascend-toolkit/latest/set_env.sh; do
 if [ -f "$candidate" ]; then cann_env=$candidate; break; fi
done
test -n "$cann_env"
source "$cann_env"
printf 'CANN environment %s, ASCEND_HOME_PATH=%s\n' "$cann_env" "$ASCEND_HOME_PATH"
# A build uses no NPU; a new host may still be locating its qualification.
# The test runner must require a matching retained record before any NPU launch.
if [ -n "$qualification" ]; then test -s "$qualification"; fi
if [ "$build_mode" = full ] || [ "$build_mode" = nda-probe ]; then
 test -s "$clock_source/.ubx-clock-revision"
 test -s "$clock_install/include/tilexr_straggler.h"
fi
phase=runtime-configure
cmake -S "$root/source" -B "$root/runtime-build" -DCMAKE_BUILD_TYPE=Release \
 -DBUILD_TESTING=OFF -DTILEXR_BUILD_TESTS=OFF -DTILEXR_BUILD_UNITEST=OFF \
 -DTILEXR_BUILD_COLLECTIVES=OFF -DTILEXR_BUILD_EP=OFF -DTILEXR_BUILD_DIAGNOSTICS=OFF \
 -DCMAKE_INSTALL_PREFIX="$root/runtime-install"
phase=runtime-build
cmake --build "$root/runtime-build" -j8
cmake --install "$root/runtime-build"
test "$build_mode" = runtime
phase=urma-benchmark-configure
cmake -S "$root/source/dispatch/urma-send-benchmark" -B "$root/urma-benchmark-build" \
 -DCMAKE_BUILD_TYPE=Release -DTILEXR_INSTALL="$root/runtime-install"
phase=urma-benchmark-build
cmake --build "$root/urma-benchmark-build" -j8
printf '%s\n' "$revision" > "$root/build-revision"
printf '%s\n' "$build_mode" > "$root/build-mode"
printf '%s\n' "$tail_diagnostics" > "$root/build-tail-diagnostics"
phase=complete
printf '{"built":true}\n' >&3
