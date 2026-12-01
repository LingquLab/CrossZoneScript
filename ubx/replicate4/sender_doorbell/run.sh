#!/usr/bin/env bash
set -eo pipefail
cd "$1"
stage=setup
exec 3>&1 >run.log 2>&1
trap 'code=$?; printf "%s %s\n" "$stage" "$code" >run-status.txt; exit "$code"' EXIT
for variant in base copy; do
    mkdir -p "$variant"
    tar -xzf "$variant.tar.gz" -C "$variant"
done
base="$PWD/base/dispatch/dispatch-release"
copy="$PWD/copy/dispatch/dispatch-release"
stage=toolkit
source /usr/local/Ascend/cann-9.3.0/set_env.sh
stage=build
cmake -S harness -B build -DBASE="$base" -DCOPY="$copy" -DCMAKE_BUILD_TYPE=Release
cmake --build build -j4
stage=fixture
cmp "$base/testcase/ep32-full/bs32/expert_ids.bin" "$copy/testcase/ep32-full/bs32/expert_ids.bin"
stage=occupancy
device=""
for npu in {15..0}; do
    if timeout 8 npu-smi info -t proc-mem -i "$npu" | grep -q 'No process in device'; then
        device=$npu
        break
    fi
done
[[ -n "$device" ]]
stage=benchmark
printf '%s\n' "$device" >device.txt
timeout 240 build/bench "$device" build/base.o build/copy.o "$base/testcase/ep32-full/bs32/expert_ids.bin" >samples.csv
stage=statistics
python3 harness/summarize.py samples.csv "$device" | tee result.json >&3
stage=complete
