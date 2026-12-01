#!/usr/bin/env bash
# Build only the benchmark and reuse the already qualified IPC runtime.
set -eo pipefail
interference_root=$1
mkdir "$interference_root/source"
tar -xzf "$interference_root/source.tar.gz" -C "$interference_root/source"
. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh >/dev/null 2>&1
cmake -S "$interference_root/source/experiments/intra_server_forward" -B "$interference_root/build" \
  -DCMAKE_BUILD_TYPE=Release -DTILEXR_INSTALL=/root/ubx-intra-forward-aebbbdff8495/install \
  >"$interference_root/configure.log" 2>&1
cmake --build "$interference_root/build" -j4 >"$interference_root/build.log" 2>&1
python3 - "$interference_root" <<'PY'
import hashlib,json,pathlib,sys
root=pathlib.Path(sys.argv[1])
names=['ubx_forward_worker','ubx_intra_server_interference.o','ubx_intra_server_forward.o']
hashes={name:hashlib.sha256((root/'build'/name).read_bytes()).hexdigest() for name in names}
(root/'build-hashes.json').write_text(json.dumps(hashes,indent=2))
print(json.dumps({'stage':'built','hashes':hashes,'clock_synchronization':False}))
PY
