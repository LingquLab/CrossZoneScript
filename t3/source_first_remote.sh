#!/usr/bin/env bash
# Build and run T3 with local source ordering enabled on eight idle devices.
set -eo pipefail
umask 077
export LC_ALL=C
run="$PWD"
stage=source
trap 'rc=$?; printf "%s rc=%s at %s\n" "$stage" "$rc" "$(date -u +%FT%TZ)" >>"$run/status.log"' EXIT
mark_stage() {
    stage=$1
    printf '%s %s\n' "$stage" "$(date -u +%FT%TZ)" >>"$run/status.log"
}
printf '%s  source.tar.gz\n' "$1" | sha256sum -c >source.log
mkdir src
tar -xzf source.tar.gz -C src
python3 rootinfo.py >rootinfo.log 2>&1

mark_stage environment
cd "$run/src"
source /usr/local/Ascend/cann/set_env.sh >"$run/environment.log" 2>&1
source scripts/common_env.sh >>"$run/environment.log" 2>&1
unset ASCEND_RT_VISIBLE_DEVICES
export TILEXR_UDMA_ROOTINFO_PATH="$run/udma-rootinfo.json"
npu-smi info -l >"$run/devices.log"
command -v msprof >>"$run/environment.log"
export ASCEND_PROCESS_LOG_PATH="$run/plog"
mkdir -p "$ASCEND_PROCESS_LOG_PATH"

mark_stage build
build="$run/build"
{
    timeout 180 cmake -S . -B "$build" -DCMAKE_BUILD_TYPE=Release -DTILEXR_BUILD_COMBINE_HT=ON \
        -DTILEXR_BUILD_UNITEST=OFF -DBUILD_TESTING=ON -DTILEXR_COMBINE_HT_SIM_SEND=OFF \
        -DTILEXR_COMBINE_HT_SST_FP32=OFF -DTILEXR_ENABLE_PROFILING=OFF
    timeout --kill-after=10 1200 cmake --build "$build" --target tilexr_combine_ht_test -j8
    env TILEXR_COMBINE_HT_LOCAL_SOURCE_FIRST=1 ctest --test-dir "$build" \
        --no-tests=error -R '^tilexr_combine_ht_contract$' --output-on-failure
    timeout 90 c++ -std=c++14 -Iinclude -Isrc/moonep/combine_ht/common -Isrc/ep/combine_ht \
        "$run/source_first.cpp" src/moonep/combine_ht/host/combine_ht_prefill.cpp -o "$run/layout-probe"
} >"$run/build.log" 2>&1

mark_stage layout
default_layout=$(env -u TILEXR_COMBINE_HT_LOCAL_SOURCE_FIRST "$run/layout-probe")
enabled_layout=$(env TILEXR_COMBINE_HT_LOCAL_SOURCE_FIRST=1 "$run/layout-probe")
disabled_layout=$(env TILEXR_COMBINE_HT_LOCAL_SOURCE_FIRST=0 "$run/layout-probe")
printf '%s\n' "$default_layout" "$enabled_layout" "$disabled_layout" >"$run/layout.txt"
[[ $default_layout == "$enabled_layout" && $enabled_layout == '1 '* && $disabled_layout == '0 '* ]]

binary="$build/src/moonep/combine_ht/tilexr_combine_ht_test"
suite=(python3 -u "$run/retry_idle.py" tests/moonep_combine_ht/perf_suite/T3_intra_policy/run.py
       --binary "$binary" --server 0 --devices 0 1 2 3 4 5 6 7 --case-timeout 300 --idle-timeout "$2")
smoke=(--intra-cores 8 --reducers 32 --chunk 4096 --splits 1 --wait 0 --warmup 0 --rounds 1)
mark_stage smoke-default
env -u TILEXR_COMBINE_HT_LOCAL_SOURCE_FIRST "${suite[@]}" "${smoke[@]}" --output "$run/smoke-default" \
    >"$run/smoke-default.log" 2>&1
mark_stage smoke-enabled
export TILEXR_COMBINE_HT_LOCAL_SOURCE_FIRST=1
"${suite[@]}" "${smoke[@]}" --output "$run/smoke-enabled" >"$run/smoke-enabled.log" 2>&1
mark_stage suite
"${suite[@]}" --routes "$run/smoke-enabled/routes.bin" --output "$run/results" >"$run/suite.log" 2>&1

mark_stage archive
cd "$run"
tar -czf measurements.tar.gz results/report.json results/cases.json results/manifest.json \
    results/rank-times.csv smoke-enabled/routes.bin smoke-default/report.json smoke-enabled/report.json layout.txt
python3 summarize_source_first.py
mark_stage complete
