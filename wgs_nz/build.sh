set -eo pipefail
base="$PWD"
sdk=/usr/local/Ascend/cann-9.2.2
source "$sdk/set_env.sh"
cd "$base"
python3 generate.py "$1"
d="$1/tests/megamoe_pooled"
inc="$1/deep_gemm/include"
for mode in single split cache cursor ahead; do
    flags=()
    case $mode in
        single) ;;
        split) flags=(-Ioverlay -DWGS_LOOKAHEAD=0 -DWGS_FRONTIER=0) ;;
        cache) flags=(-Ioverlay -DWGS_LOOKAHEAD=1 -DWGS_FRONTIER=0) ;;
        cursor) flags=(-Ioverlay -DWGS_LOOKAHEAD=0 -DWGS_FRONTIER=1) ;;
        ahead) flags=(-Ioverlay -DWGS_LOOKAHEAD=1 -DWGS_FRONTIER=1) ;;
    esac
CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts "$sdk/bin/bisheng" -O2 --npu-arch=dav-3510 --cce-aicore-only "${flags[@]}" -mllvm -enable-hiipu-vf-loop-unroll -mllvm -cce-aicore-dcpreload-args=false -Wno-deprecated-declarations -std=c++20 -I"$inc" -I"$sdk/aarch64-linux/asc/include/adv_api" -c "$d/wgs_stage2_npu.asc" -o "$mode.rel.o"
"$sdk/bin/ld.lld" -m aicorelinux -Ttext 0 --no-mmap-output-file "$mode.rel.o" -o "$mode.o"
done
for single in 0 1; do
g++ -DSINGLE=$single -O2 -std=c++20 -shared -fPIC -Wl,-Bsymbolic -I"$inc" -I"$d" -I"$sdk/include" bridge.cpp -L"$sdk/lib64" -Wl,-rpath,"$sdk/lib64" -lascendcl -o "bridge$single.so"
done
