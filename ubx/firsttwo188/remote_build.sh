#!/usr/bin/env bash
# Build only the IPC runtime and independent forwarding test in a task-owned directory.
set -euo pipefail
forward_root=$1
forward_revision=$2
forward_stage=setup
on_exit() {
    forward_rc=$?
    if [ "$forward_rc" -ne 0 ]; then
        python3 - "$forward_root" "$forward_stage" "$forward_rc" <<'PY'
import json,sys
from pathlib import Path
root,stage,rc=sys.argv[1:]
p=Path(root)/(stage+'.log')
print(json.dumps({'stage':stage,'exit':int(rc),'log':str(p),'tail':p.read_text(errors='replace').splitlines()[-28:] if p.is_file() else []}))
PY
    fi
}
trap on_exit EXIT
mkdir -p "$forward_root/source/3rdparty/spdlog" "$forward_root/source/3rdparty/picojson"
tar -xzf "$forward_root/source.tar.gz" -C "$forward_root/source"
tar -xzf "$forward_root/spdlog.tar.gz" -C "$forward_root/source/3rdparty/spdlog"
tar -xzf "$forward_root/picojson.tar.gz" -C "$forward_root/source/3rdparty/picojson"
# CANN's environment script references unset optional shell variables.
set +u
. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
set -u
forward_stage=runtime-configure
cmake -S "$forward_root/source" -B "$forward_root/runtime-build" -DCMAKE_BUILD_TYPE=Release \
    -DBUILD_TESTING=OFF -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_RDMA=OFF \
    -DCMAKE_INSTALL_PREFIX="$forward_root/install" >"$forward_root/$forward_stage.log" 2>&1
forward_stage=runtime-build
cmake --build "$forward_root/runtime-build" -j4 >"$forward_root/$forward_stage.log" 2>&1
forward_stage=runtime-install
cmake --install "$forward_root/runtime-build" >"$forward_root/$forward_stage.log" 2>&1
forward_stage=benchmark-configure
cmake -S "$forward_root/source/experiments/intra_server_forward" -B "$forward_root/build" \
    -DCMAKE_BUILD_TYPE=Release -DTILEXR_INSTALL="$forward_root/install" >"$forward_root/$forward_stage.log" 2>&1
forward_stage=benchmark-build
cmake --build "$forward_root/build" -j4 >"$forward_root/$forward_stage.log" 2>&1
python3 - "$forward_root" "$forward_revision" <<'PY'
import hashlib,json,sys
from pathlib import Path
root=Path(sys.argv[1])
artifacts={name:hashlib.sha256((root/'build'/name).read_bytes()).hexdigest() for name in ('ubx_intra_server_forward.o','ubx_forward_worker')}
print(json.dumps({'stage':'built','revision':sys.argv[2],'artifacts':artifacts,'clock_synchronization':False}))
PY
