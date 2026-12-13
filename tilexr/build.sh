#!/usr/bin/env bash
set -eo pipefail
base=$1
revision=$2
cd "$base"
exec 9>"$base/build.lock"
flock -n 9 || { echo 'T7 another build owns this work directory'; exit 75; }
stage=environment
log="$base/build.log"
report_failure() {
    rc=$?
    if (( rc )); then
        printf 'T7 failed at %s (rc=%d), log %s\n' "$stage" "$rc" "$log"
        if test -f "$log"; then
            grep -im5 -E 'CMake Error|fatal error:|error:|undefined reference|not found|Permission denied' "$log" | cut -c1-200 | sed 's/^/T7 /' || true
        fi
    fi
}
trap report_failure EXIT
source /usr/local/Ascend/cann-9.2.0/set_env.sh >/dev/null 2>&1 || test -n "$ASCEND_HOME_PATH"
export TMPDIR="$base/tmp"
if ! command -v cmake >/dev/null; then
    for tool in /var/tmp/tilexr-t7-cann92-build-*/tools/cmake/bin/cmake; do
        if test -x "$tool" && "$tool" --version >/dev/null; then
            export PATH="$(dirname "$tool"):$PATH"
            break
        fi
    done
fi
command -v cmake >/dev/null || { echo 'T7 missing native CMake'; exit 3; }
if ! command -v c++ >/dev/null && ! command -v g++ >/dev/null; then
    for cxx in "$ASCEND_HOME_PATH"/compiler/ccec_compiler/bin/bisheng "$ASCEND_HOME_PATH"/bin/bisheng; do
        if test -x "$cxx"; then export CXX="$cxx"; break; fi
    done
fi
stage=configure
cmake -S src -B build -DCMAKE_BUILD_TYPE=Release -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_EP=OFF \
    -DBUILD_TESTING=ON -DTILEXR_BUILD_EP_COMBINE_HT=ON -DTILEXR_ENABLE_PROFILING:BOOL=ON \
    -DTILEXR_EP_COMBINE_HT_SIM_SEND=OFF -DTILEXR_EP_COMBINE_HT_SST_FP32=OFF > "$log" 2>&1
stage=compile
cmake --build build --target tilexr_combine_ht_test --parallel 6 >> "$log" 2>&1
stage=host-contract
bin="$base/build/src/moonep/combine_ht/tilexr_combine_ht_test"
test -x "$bin"
grep -qx 'TILEXR_ENABLE_PROFILING:BOOL=ON' build/CMakeCache.txt
ldd "$bin" > "$base/linked-libraries.txt"
if grep -q 'not found' "$base/linked-libraries.txt"; then
    grep 'not found' "$base/linked-libraries.txt" | cut -c1-120 | sed 's/^/T7 /'
    exit 6
fi
"$bin" --mode host >> "$log" 2>&1
sha=$(sha256sum "$bin" | cut -d' ' -f1)
printf '%s %s\n' "$revision" "$sha" > build.ok.tmp
mv build.ok.tmp build.ok
printf 'T7 verified sha256=%s host_contract=pass free_GiB=%s\n' "$sha" "$(df --output=avail -BG "$base" | tail -1 | tr -dc '0-9')"
