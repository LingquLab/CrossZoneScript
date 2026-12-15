set -eo pipefail
root=$PWD
mkdir -p "$root/tmp"
export TMPDIR="$root/tmp" PYTHONDONTWRITEBYTECODE=1 OMP_NUM_THREADS=1
cd "$root/src"
if [[ -f /opt/deepgemm-ep64/etc/worker-env.sh ]]; then
    source /opt/deepgemm-ep64/etc/worker-env.sh
elif [[ -f /usr/local/Ascend/ascend-toolkit/latest/set_env.sh ]]; then
    source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
elif [[ -f /usr/local/Ascend/ascend-toolkit/set_env.sh ]]; then
    source /usr/local/Ascend/ascend-toolkit/set_env.sh
elif [[ -f /usr/local/Ascend/cann/set_env.sh ]]; then
    source /usr/local/Ascend/cann/set_env.sh
fi
for py in "${EP64_PYTHON:-python3}" python3 /usr/local/python3.12.13/bin/python3.12 /usr/local/bin/python3.11; do
    if command -v "$py" >/dev/null && "$py" -c 'import torch, torch_npu' >"$root/import.log" 2>&1; then break; fi
    py=""
done
if [[ -z "$py" ]]; then echo NO_TORCH_NPU_INTERPRETER; exit 0; fi
toolchain=${ASCEND_HOME_PATH:-${ASCEND_TOOLKIT_HOME:-/usr/local/Ascend/ascend-toolkit/latest}}/tools/hcc/bin/$(uname -m)-target-linux-gnu
if [[ -z ${CXX:-} && -x "$toolchain-g++" ]] && ! c++ -std=c++20 -E -x c++ - >/dev/null 2>&1 <<< '#include <format>'; then
    export CXX="$toolchain-g++" CC="$toolchain-gcc"
    if [[ -f /usr/include/elfutils/libdwfl.h ]]; then export CPATH="${CPATH:+$CPATH:}/usr/include"; fi
fi
ext=$("$py" -c 'import sysconfig; print("_C"+sysconfig.get_config_var("EXT_SUFFIX"))')
sdk=/usr/local/Ascend/ascend-toolkit/latest
echo '#include <deep_gemm/dispatch_baseline.hpp>' > "$root/device.asc"
sed -n '/^static void __instantiate() {$/,+2p' csrc/apis/mega_moe.hpp | grep -B1 -A1 'dispatch_baseline_impl' >> "$root/device.asc"
grep -q dispatch_baseline_impl "$root/device.asc"
nice -n 12 "$sdk/bin/bisheng" -O2 --npu-arch=dav-3510 --cce-aicore-only \
    -mllvm -enable-hiipu-vf-loop-unroll -mllvm -cce-aicore-dcpreload-args=false \
    --cce-disable-vf-stack-reserved-ubuf -std=c++17 -I"$PWD/deep_gemm/include" \
    -I"$sdk/aarch64-linux/asc/include/adv_api" -I"$sdk/aarch64-linux/include/ascendc/include/adv_api" \
    "$root/device.asc" -o "$root/device.rel.o"
"$sdk/bin/ld.lld" -m aicorelinux -Ttext 0 --no-mmap-output-file -o "$root/device.o" "$root/device.rel.o"
DG_USE_LOCAL_VERSION=0 MAX_JOBS=2 "$py" setup.py build_ext --build-lib "$root/lib" --build-temp "$root/obj"
mapfile -t libs < <(find "$root/lib" -name "$ext" -type f)
test "${#libs[@]}" = 1
cp "${libs[0]}" "deep_gemm/$ext"
cd "$root"
sha256sum src/deep_gemm/_C*.so device.o src/deep_gemm/include/deep_gemm/dispatch_baseline.hpp src/tests/dispatch_comm/*.py > artifacts.sha256
