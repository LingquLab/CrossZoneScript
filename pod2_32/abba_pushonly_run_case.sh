#!/usr/bin/env bash
set -eo pipefail
[[ $# == 6 ]] || exit 2
result=$(realpath -- "$1")
node_rank=$2
case_name=$3
port=$4
domain=$5
phase=$6
script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
[[ $node_rank == 0 || $node_rank == 1 ]] || exit 2
[[ $phase == perf || $phase == profile ]] || exit 2
[[ $case_name == "sentinel-16p-bs256-pushonlyabba1217-tokenmajor-$phase-mte" ]] || exit 2
exec 9>"$result/eight-npu.lock"
flock -n 9 || { echo '8P lock unavailable' >&2; exit 4; }
for device in {0..7}; do
    occupancy=$(timeout 7s npu-smi info -t proc-mem -i "$device")
    [[ $occupancy == *'No process in device.'* ]] || exit 3
done
snapshot="$result/pushonly1217-tokenmajor"
work="$result/pushonlyabba1217-tokenmajor-ep16-work"
out="$result/$case_name/node$node_rank"
mkdir -p "$result/$case_name"
mkdir "$out"
export RANK="$node_rank" PYTHONPATH="$snapshot:$snapshot/tests:$script_dir" PYTHONUNBUFFERED=1
export DG_JIT_CACHE_DIR="${MEGAMOE_JIT_RAM_DIR:?}"
cd "$snapshot"
status=0
timeout -k 20s 1080s python3 "$script_dir/abba_pushonly_bench.py" \
    --snapshot "$snapshot" --work "$work" --output "$out" \
    --master "${MEGAMOE_MASTER_ADDR:?}" --port "$port" --domain "$domain" --phase "$phase" \
    > "$out/run.log" 2>&1 || status=$?
echo "$status" > "$out/exit"
if (( status != 0 )); then tail -45 "$out/run.log"; fi
exit "$status"
