set -eo pipefail
base="$PWD"
sdk=/usr/local/Ascend/cann-9.2.2
source "$sdk/set_env.sh"
cd "$base"
python3 generate.py "$1"
d="$1/tests/megamoe_pooled"
inc="$1/deep_gemm/include"
for mode in split ahead; do
ahead=0
if [ "$mode" = ahead ]; then ahead=1; fi
CCC_OVERRIDE_OPTIONS=+-U__cpp_concepts "$sdk/bin/bisheng" -O2 --npu-arch=dav-3510 --cce-aicore-only -DWGS_LOOKAHEAD=$ahead -mllvm -enable-hiipu-vf-loop-unroll -mllvm -cce-aicore-dcpreload-args=false -Wno-deprecated-declarations -std=c++20 -Ioverlay -I"$inc" -I"$sdk/aarch64-linux/asc/include/adv_api" -c "$d/wgs_stage2_npu.asc" -o "$mode.rel.o"
"$sdk/bin/ld.lld" -m aicorelinux -Ttext 0 --no-mmap-output-file "$mode.rel.o" -o "$mode.o"
done
g++ -O2 -std=c++20 -shared -fPIC -Wl,-Bsymbolic -Ioverlay -I"$inc" -I"$d" -I"$sdk/include" bridge.cpp -L"$sdk/lib64" -Wl,-rpath,"$sdk/lib64" -lascendcl -o bridge.so
