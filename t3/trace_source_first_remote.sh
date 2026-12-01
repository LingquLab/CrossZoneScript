#!/usr/bin/env bash
# Build DirectWriter support and capture selected cases from a completed T3 matrix.
set -eo pipefail
umask 077
export LC_ALL=C
run=$PWD
trace=$run/trace-followup
stage=verify
trap 'rc=$?; printf "%s rc=%s at %s\n" "$stage" "$rc" "$(date -u +%FT%TZ)" >>"$trace/status.log"' EXIT
printf '%s  source.tar.gz\n' "$1" | sha256sum -c >"$trace/source.log"
grep -q '^complete rc=0 at ' status.log
cd "$run/src"
source /usr/local/Ascend/cann/set_env.sh >"$trace/environment.log" 2>&1
source scripts/common_env.sh >>"$trace/environment.log" 2>&1
unset ASCEND_RT_VISIBLE_DEVICES
export TILEXR_UDMA_ROOTINFO_PATH="$run/udma-rootinfo.json"
export ASCEND_PROCESS_LOG_PATH="$trace/plog"
export PYTHONPATH="$PWD/tools/profiling/python"
mkdir -p "$ASCEND_PROCESS_LOG_PATH"

stage=build
printf '%s %s\n' "$stage" "$(date -u +%FT%TZ)" >>"$trace/status.log"
build="$trace/build"
{
    timeout 180 cmake -S . -B "$build" -DCMAKE_BUILD_TYPE=Release -DTILEXR_BUILD_COMBINE_HT=ON \
        -DTILEXR_BUILD_UNITEST=OFF -DBUILD_TESTING=ON -DTILEXR_COMBINE_HT_SIM_SEND=OFF \
        -DTILEXR_COMBINE_HT_SST_FP32=OFF -DTILEXR_ENABLE_PROFILING=ON
    timeout --kill-after=10 1200 cmake --build "$build" --target tilexr_combine_ht_test -j8
    env TILEXR_COMBINE_HT_LOCAL_SOURCE_FIRST=1 ctest --test-dir "$build" \
        --no-tests=error -R '^tilexr_combine_ht_contract$' --output-on-failure
} >"$trace/build.log" 2>&1
stage=capture
printf '%s %s\n' "$stage" "$(date -u +%FT%TZ)" >>"$trace/status.log"
python3 "$trace/trace_source_first_cases.py" "$run" "$2" >"$trace/capture.log" 2>&1
stage=complete
