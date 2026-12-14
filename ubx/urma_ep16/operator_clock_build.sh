# 为完整算子测试构建独立校时工具；不启动NPU，详细构建输出保留在目标目录。
set -eo pipefail
root=$1
cann_env=$2
clock_source=$3
clock_install=$4
manifest=$5
source "$cann_env" > "$root/clock-environment.log" 2>&1
test "$(cat "$clock_source/.ubx-clock-revision")" = 3c7195b5fc8bc1584fcb05f891bc32d07e359dff
test -r "$clock_install/include/tilexr_straggler.h"
(
 cmake -S "$root/source/dispatch/dispatch-release" -B "$root/clock-build" \
  -DCMAKE_BUILD_TYPE=Release -DBUILD_TESTING=OFF -DUBX_EP_SIZE=16 \
  -DUBX_BUILD_HARDWARE_TESTS=ON -DUBX_BUILD_CLOCK_CALIBRATOR=ON \
  -DTILEXR_INSTALL="$root/runtime-install" \
  -DUBX_CLOCK_TILEXR_SOURCE="$clock_source" -DUBX_CLOCK_TILEXR_INSTALL="$clock_install"
 cmake --build "$root/clock-build" --target ubx_clock_calibrate ubx_clock_wait_kernel -j8
) > "$root/clock-build.log" 2>&1
python3 - "$root" "$manifest" <<'PY'
import hashlib,json,pathlib,sys
root=pathlib.Path(sys.argv[1]);manifest=json.loads(sys.argv[2]);candidate={}
for directory in ('kernel','include','host'):
    right=root/'source/dispatch/dispatch-release'/directory
    candidate.update({directory+'/'+str(p.relative_to(right)):hashlib.sha256(p.read_bytes()).hexdigest() for p in right.rglob('*') if p.is_file()})
assert candidate==manifest['files'],'operator implementation changed from pinned source manifest'
kernel=hashlib.sha256((root/'dispatch-build/ubx_operator_head.o').read_bytes()).hexdigest()
print(json.dumps(dict(clock_tools_built=True,kernel_host_sources_match=True,kernel_sha256=kernel,
    source_manifest_baseline=manifest['baseline'],source_files_verified=len(candidate),
    clock_revision='3c7195b5fc8bc1584fcb05f891bc32d07e359dff')))
PY
