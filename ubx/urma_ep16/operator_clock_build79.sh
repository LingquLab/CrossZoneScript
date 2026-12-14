# 为完整算子测试构建独立校时工具；不启动NPU，详细构建输出保留在目标目录。
set -eo pipefail
root=$1
deps=/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79
source /usr/local/Ascend/cann-9.3.0/set_env.sh
test "$(cat "$deps/clock-source/.ubx-clock-revision")" = 3c7195b5fc8bc1584fcb05f891bc32d07e359dff
test -r "$deps/clock-install/include/tilexr_straggler.h"
(
 cmake -S "$root/source/dispatch/dispatch-release" -B "$root/clock-build" \
  -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF -DUBX_EP_SIZE=16 \
  -DUBX_BUILD_HARDWARE_TESTS=ON -DUBX_BUILD_CLOCK_CALIBRATOR=ON \
  -DTILEXR_INSTALL="$root/runtime-install" \
  -DUBX_CLOCK_TILEXR_SOURCE="$deps/clock-source" -DUBX_CLOCK_TILEXR_INSTALL="$deps/clock-install"
 cmake --build "$root/clock-build" --target ubx_clock_calibrate ubx_clock_wait_kernel -j8
) > "$root/clock-build.log" 2>&1
python3 - "$root" <<'PY'
import hashlib,json,pathlib,sys
root=pathlib.Path(sys.argv[1]);baseline=pathlib.Path('/root/ubx-ep16-urma-bac66bbde93c')
for directory in ('kernel','include','host'):
    left=baseline/'source/dispatch/dispatch-release'/directory
    right=root/'source/dispatch/dispatch-release'/directory
    original={str(p.relative_to(left)):hashlib.sha256(p.read_bytes()).hexdigest() for p in left.rglob('*') if p.is_file()}
    candidate={str(p.relative_to(right)):hashlib.sha256(p.read_bytes()).hexdigest() for p in right.rglob('*') if p.is_file()}
    assert original and original==candidate,'operator implementation changed: '+directory
kernel=hashlib.sha256((root/'dispatch-build/ubx_operator_head.o').read_bytes()).hexdigest()
assert kernel=='d6e690205584fa39df74e30630a6572929d4e656fc2165c8fe37d863f3d7d6b9','operator ELF differs from successful baseline'
print(json.dumps(dict(clock_tools_built=True,kernel_host_sources_match=True,kernel_sha256=kernel,
    clock_revision='3c7195b5fc8bc1584fcb05f891bc32d07e359dff')))
PY
