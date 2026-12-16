#!/usr/bin/env bash
# Copyright (c) 2026 TileXR Project.
# 在已确认的独立目录完整构建指定 TileXR 版本及独立对照程序。
set -euo pipefail
source_dir=${1:?source directory}
run_dir=${2:?independent run directory}
revision=${3:?fixed revision}
profile=${4:-OFF}
if test -e "$source_dir/.git"; then
  test "$(git -C "$source_dir" rev-parse HEAD)" = "$revision"
  test -z "$(git -C "$source_dir" status --porcelain --untracked-files=no)"
else
  python3 - "$source_dir" "$revision" <<'VERIFY'
import sys,json,hashlib
from pathlib import Path
src=Path(sys.argv[1]); identity=json.loads((src.parent/'source-identity.json').read_text())
assert identity['revision']==sys.argv[2]
for name,digest in identity['sha256'].items():
 assert hashlib.sha256((src.parent/name).read_bytes()).hexdigest()==digest,name
VERIFY
fi
mkdir -p "$run_dir"
set +u
if test -f /usr/local/Ascend/ascend-toolkit/set_env.sh; then
  source /usr/local/Ascend/ascend-toolkit/set_env.sh
elif test -f /usr/local/Ascend/ascend-toolkit/latest/set_env.sh; then
  source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
fi
source "$source_dir/scripts/common_env.sh"
set -u
cmake -S "$source_dir" -B "$run_dir/build" \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$run_dir/install" -DCMAKE_INSTALL_LIBDIR=lib \
  -DTILEXR_BUILD_COLLECTIVES=ON -DTILEXR_BUILD_DIAGNOSTICS=ON \
  -DTILEXR_BUILD_TESTS=ON -DTILEXR_BUILD_UNITEST=OFF -DBUILD_TESTING=OFF \
  -DTILEXR_COLLECTIVES_SOC_TYPE=Ascend950 -DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950 \
  -DTILEXR_COLLECTIVES_ENABLE_PROFILING="$profile" > "$run_dir/configure.log" 2>&1
cmake --build "$run_dir/build" -j8 > "$run_dir/build.log" 2>&1
cmake --install "$run_dir/build" > "$run_dir/install.log" 2>&1
mpicxx -O3 -std=c++17 "$(dirname "$0")/alltoall_verify.cpp" \
  -I"$run_dir/install/include" -I"$ASCEND_HOME_PATH/include" -I"$ASCEND_HOME_PATH/aarch64-linux/include" \
  -L"$run_dir/install/lib" -L"$ASCEND_HOME_PATH/lib64" -L"$ASCEND_HOME_PATH/aarch64-linux/lib64" \
  -ltilexr-collectives -ltilexr-diagnostics -ltile-comm -lascendcl -lhccl -pthread \
  -Wl,-rpath,"$run_dir/install/lib" -o "$run_dir/alltoall_verify" > "$run_dir/harness-build.log" 2>&1
find "$run_dir/install" -type f -print0 | sort -z | xargs -0 sha256sum > "$run_dir/artifact-sha256.txt"
sha256sum "$run_dir/alltoall_verify" >> "$run_dir/artifact-sha256.txt"
readelf -d "$run_dir/install/lib/libtilexr-collectives.so" > "$run_dir/dynamic.txt"
if grep -E 'RPATH|RUNPATH' "$run_dir/dynamic.txt" | grep '/devlib'; then exit 3; fi
LD_LIBRARY_PATH="$run_dir/install/lib:${LD_LIBRARY_PATH:-}" ldd -r "$run_dir/alltoall_verify" > "$run_dir/ldd.txt" 2>&1
if grep -E 'not found|undefined symbol' "$run_dir/ldd.txt"; then exit 4; fi
