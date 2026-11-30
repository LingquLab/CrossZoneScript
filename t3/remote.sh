#!/usr/bin/env bash
# Build the pinned source, run the official T3 suite, and package the measurements.
set -eo pipefail
umask 077
export LC_ALL=C
run="$PWD"
stage=source
trap 'rc=$?; printf "%s rc=%s at %s\n" "$stage" "$rc" "$(date -u +%FT%TZ)" >>"$run/status.log"' EXIT
previous=${3:-}
build_root="$run"
suite_command=(python3 -u)
if [[ -n "$previous" ]]; then
    build_root="$HOME/.cache/$previous"
    [[ $(tail -n 1 "$build_root/status.log") == "suite rc=1 "* ]]
    grep -qE '^subprocess.TimeoutExpired:.*npu-smi' "$build_root/suite.log"
    test -z "$(find "$build_root/results" -name 'rank-*.log' -print -quit)"
    printf '%s  %s\n' "$1" "$build_root/source.tar.gz" | sha256sum -c >source.log
    suite_command+=("$run/retry_idle.py")
else
    printf '%s  source.tar.gz\n' "$1" | sha256sum -c >source.log
    mkdir src
    tar -xzf source.tar.gz -C src
    python3 rootinfo.py >rootinfo.log 2>&1
fi
stage=environment
cd "$build_root/src"
source /usr/local/Ascend/cann/set_env.sh >"$run/environment.log" 2>&1
source scripts/common_env.sh >>"$run/environment.log" 2>&1
unset ASCEND_RT_VISIBLE_DEVICES
export TILEXR_UDMA_ROOTINFO_PATH="$build_root/udma-rootinfo.json"
export PYTHONPATH="$PWD/tools/profiling/python"
npu-smi info -l >"$run/devices.log"
command -v msprof >>"$run/environment.log"
export ASCEND_PROCESS_LOG_PATH="$run/plog"
mkdir -p "$ASCEND_PROCESS_LOG_PATH"

if [[ -z "$previous" ]]; then
    for mode in OFF ON; do
        stage="build-$mode"
        printf '%s %s\n' "$stage" "$(date -u +%FT%TZ)" >>"$run/status.log"
        build="$run/build-$mode"
        {
            cmake -S . -B "$build" -DCMAKE_BUILD_TYPE=Release -DTILEXR_BUILD_COMBINE_HT=ON \
                -DTILEXR_BUILD_UNITEST=OFF -DBUILD_TESTING=ON -DTILEXR_COMBINE_HT_SIM_SEND=OFF \
                -DTILEXR_COMBINE_HT_SST_FP32=OFF -DTILEXR_ENABLE_PROFILING="$mode"
            timeout --kill-after=10 1200 cmake --build "$build" --target tilexr_combine_ht_test -j8
            ctest --test-dir "$build" -N -R '^tilexr_combine_ht_contract$' >"$run/contract-$mode.log"
            grep -qE 'Total Tests: [1-9]' "$run/contract-$mode.log"
            ctest --test-dir "$build" -R '^tilexr_combine_ht_contract$' --output-on-failure
        } >"$run/build-$mode.log" 2>&1
    done

fi

stage=suite
printf '%s %s\n' "$stage" "$(date -u +%FT%TZ)" >>"$run/status.log"
target=src/moonep/combine_ht/tilexr_combine_ht_test
"${suite_command[@]}" tests/moonep_combine_ht/perf_suite/T3_intra_policy/run.py \
    --binary "$build_root/build-OFF/$target" --profile-binary "$build_root/build-ON/$target" \
    --server 0 --devices 0 1 2 3 4 5 6 7 --cycles-per-us 1000 \
    --case-timeout 300 --idle-timeout "$2" --output "$run/results" >"$run/suite.log" 2>&1

cd "$run"
stage=archive
readarray -t captures < <(find results -mindepth 2 -maxdepth 2 -type d -name profile_typical)
[[ ${#captures[@]} == 1 ]]
capture=${captures[0]}
case_directory=${capture%/profile_typical}
trace_id=${case_directory#results/}
raw_captures=("$capture"/capture.rank*.round0.records)
[[ ${#raw_captures[@]} == 8 && -s "$capture/$trace_id.perfetto.json" && -s "$capture/report.md" ]]
tar -czf typical-trace.tar.gz "$capture"
tar -czf measurements.tar.gz results/report.json results/cases.json results/manifest.json results/rank-times.csv results/routes.bin
python3 - "$trace_id" <<'PY'
import csv
import hashlib
import json
from pathlib import Path
import sys

report = json.loads(Path("results/report.json").read_text())
assert len(report["cases"]) == 240 and report["warmup"] == 5 and report["rounds"] == 20
with Path("results/rank-times.csv").open() as source:
    sample_count = sum(1 for _ in csv.DictReader(source))
assert sample_count == 240 * 8 * 20
trace_dir = Path("results", sys.argv[1], "profile_typical")
with (trace_dir / "decoded_events.csv").open() as source:
    event_count = sum(1 for _ in csv.DictReader(source))
assert event_count > 0
fields = ["intra_cores", "reducers", "chunk", "splits", "wait"]
metrics = ["kernel_us_max_median", "kernel_us_max_p95", "acl_us_max_median", "acl_us_max_p95"]
summary = {
    "context": {k: report[k] for k in (
        "devices", "servers", "dispatch_ep", "tokens", "hidden", "topk", "experts",
        "dtype", "warmup", "rounds", "routes_sha256")},
    "cann": Path(report["cann_path"]).name,
    "trace_case": sys.argv[1],
    "trace_ranks": 8,
    "trace_events": event_count,
    "samples": sample_count,
    "columns": fields + metrics,
    "cases": [
        [case[key] for key in fields] +
        [round(case["summary"][kind]["max"][stat], 4)
         for kind in ("kernel_us", "acl_us") for stat in ("median", "p95")]
        for case in report["cases"]
    ],
    "archives": {},
}
for filename in ("measurements.tar.gz", "typical-trace.tar.gz"):
    path = Path(filename)
    with path.open("rb") as data:
        sha = hashlib.sha256()
        for block in iter(lambda: data.read(1024 * 1024), b""):
            sha.update(block)
    summary["archives"][filename] = {"bytes": path.stat().st_size, "sha256": sha.hexdigest()}
Path("summary.json").write_text(json.dumps(summary, separators=(",", ":")))
PY
stage=complete
