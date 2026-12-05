#!/usr/bin/env bash
# Copyright (c) 2026 TileXR Project.
# 所有生成文件限定在用户授权目录；构建固定提交的 Host、外置 kernel 和 UniTest，不运行 NPU 测试。
set -eo pipefail
base=/home/h30059441/tilexr-pr271-81bb1db4
revision=81bb1db4795e855d0251830627bf09aea43f299b
mkdir -p "$base"/{logs,cache,tmp,work,results}
export TMPDIR="$base/tmp" XDG_CACHE_HOME="$base/cache" ASCEND_CACHE_PATH="$base/cache"
export ASCEND_WORK_PATH="$base/work" ASCEND_PROCESS_LOG_PATH="$base/logs/plog"
export ASCEND_GLOBAL_LOG_PATH="$base/logs" PYTHONDONTWRITEBYTECODE=1
cd "$base"
sha256sum -c transfer.sha256 >logs/transfer-verify.log
if [ ! -d source/.git ]; then
    git clone --no-checkout tilexr-full.bundle source >logs/source-import.log 2>&1
    git -C source checkout --detach "$revision" >>logs/source-import.log 2>&1
fi
test "$(git -C source rev-parse HEAD)" = "$revision"
python3 - <<'PY'
from pathlib import Path
import tarfile
root=Path('source').resolve()
with tarfile.open('dependencies.tar.gz') as archive:
    for member in archive.getmembers():
        target=(root/member.name).resolve()
        assert target.is_relative_to(root), 'unsafe archive path'
        assert member.isfile() or member.isdir(), 'unsupported archive member'
    archive.extractall(root)
PY
source /usr/local/Ascend/cann-9.2.0/set_env.sh
export ASCEND_DRIVER_PATH=/usr/local/Ascend/driver
cd source
export TILEXR_CANN_HOME=/usr/local/Ascend
source scripts/common_env.sh
export ASCEND_PROCESS_LOG_PATH="$base/logs/plog" ASCEND_GLOBAL_LOG_PATH="$base/logs"
export TMPDIR="$base/tmp" XDG_CACHE_HOME="$base/cache" ASCEND_CACHE_PATH="$base/cache"
cmake -S . -B "$base/build" -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$base/install" \
    -DCMAKE_INSTALL_LIBDIR=lib -DTILEXR_BUILD_COLLECTIVES=ON -DTILEXR_BUILD_EP=OFF \
    -DTILEXR_BUILD_UNITEST=ON -DBUILD_TESTING=OFF -DTILEXR_BUILD_TESTS=OFF \
    -DTILEXR_COLLECTIVES_SOC_TYPE=Ascend950 -DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950 \
    >"$base/logs/configure.log" 2>&1 || { tail -n 55 "$base/logs/configure.log"; exit 1; }
cmake --build "$base/build" -j 8 >"$base/logs/build.log" 2>&1 || { tail -n 65 "$base/logs/build.log"; exit 1; }
cmake --install "$base/build" >"$base/logs/install.log" 2>&1 || { tail -n 40 "$base/logs/install.log"; exit 1; }
export LD_LIBRARY_PATH="$base/install/lib:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:${LD_LIBRARY_PATH:-}"
"$base/install/bin/tilexr-unitest" --help >"$base/logs/unitest-help.log"
python3 - <<'PY'
import hashlib,json,platform,socket,subprocess
from pathlib import Path
base=Path('/home/h30059441/tilexr-pr271-81bb1db4')
files=['lib/libtile-comm.so','lib/libtilexr-collectives.so','lib/tilexr/kernels/tilexr_alltoall_mem_daf_kernel.o','libexec/tilexr-unitest/tilexr_unitest_worker']
manifest={'host':socket.gethostname(),'architecture':platform.machine(),'revision':subprocess.check_output(['git','-C',str(base/'source'),'rev-parse','HEAD'],text=True).strip(),'cann':'/usr/local/Ascend/cann-9.2.0','npu_tests_launched':False,'files':{}}
for name in files:
    path=base/'install'/name
    assert path.is_file(), name
    manifest['files'][name]=hashlib.sha256(path.read_bytes()).hexdigest()
(base/'build-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
print('BUILD_MANIFEST '+json.dumps(manifest))
PY
printf 'OFFICIAL_BENCHMARK_BINARIES\n'
for root in /home /data /opt /usr/local/Ascend; do
    [ ! -d "$root" ] || timeout 20 find -L "$root" -maxdepth 8 -type f \( -name alltoall_test -o -name all_reduce_test \) -print 2>/dev/null | head -n 15 || true
done
printf 'HCCL_RETAINED_RELEVANT_LOGS\n'
records=/home/z00946773/DC_test/dispatch_combine/run/scripts
if [ -d "$records" ]; then
    find "$records" -maxdepth 1 -type f \( -iname '*alltoall*4p*' -o -iname '*alltoall*8p*' -o -iname '*alltoall*16p*' -o -iname '*all_reduce*4p*' -o -iname '*all_reduce*8p*' -o -iname '*all_reduce*16p*' \) -print | head -n 15 || true
fi
printf 'BUILD_COMPLETE_NO_NPU_TESTS\n'
