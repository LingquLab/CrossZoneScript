#!/usr/bin/env bash
# Build the LR8 SST object at the locked paths and record its actual tool commands.
set -eo pipefail
cd /work
mkdir receipts
source /opt/sim/cann-env.sh
export ASCEND_HOME_PATH=/opt/sim/Ascend/cann-9.1.0
export ASCEND_DRIVER_PATH=/usr/local/Ascend/driver
export TILEXR_SOC_NAME=Ascend950
toolchain="$ASCEND_HOME_PATH/tools/bisheng_compiler/bin"
{
    "$toolchain/bisheng" --version
    "$toolchain/ld.lld" --version
    sha256sum "$toolchain/bisheng" "$toolchain/ld.lld"
} >receipts/compiler.log 2>&1
sha256sum /work/source-lock/SOURCE_LOCK.json /opt/sim/cann-env.sh /opt/sim/plugins/libUBusSimulator.so >receipts/environment.sha256
cmake -G 'Unix Makefiles' -S /work/source -B /work/build -DTILEXR_BUILD_COLLECTIVES=ON \
    -DTILEXR_BUILD_UNITEST=OFF -DTILEXR_BUILD_EP=OFF -DBUILD_TESTING=OFF \
    -DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950 -DTILEXR_COLLECTIVES_SOC_TYPE=Ascend950 \
    -DTILEXR_COLLECTIVES_ENABLE_PROFILING=OFF -DTILEXR_ALLTOALL_LR8_SST_SPLIT_UDMA_WRITES=ON \
    -DBISHENG_EXECUTABLE="$toolchain/bisheng" -DTILEXR_MOONEP_CCE_LINKER="$toolchain/ld.lld" \
    >receipts/configure.log 2>&1
python3 - "$1" <<'PY' >receipts/recipe.log 2>&1
from pathlib import Path
import sys

recipe, = Path('/work/build').glob('**/tilexr_alltoall_urma_lr8_kernel_sst.dir/build.make')
text = recipe.read_text()
macro = '-DTILEXR_ALLTOALL_A5_SIM_MTE_COPY=1'
assert text.count(macro) == 1
if sys.argv[1] == '0':
    recipe.write_text(text.replace(macro, macro[:-1] + '0'))
PY
cmake --build /work/build --target tilexr_alltoall_urma_lr8_kernel_sst --parallel 4 --verbose \
    >receipts/build.log 2>&1
readelf -Whs /work/build/src/collectives/sst/tilexr_alltoall_urma_lr8_kernel.o >receipts/lr8-elf.log
python3 - "$1" <<'PY'
from pathlib import Path
import hashlib
import json
import shlex
import sys

root = Path('/work')
obj = root / 'build/src/collectives/sst/tilexr_alltoall_urma_lr8_kernel.o'
lines = (root / 'receipts/build.log').read_text().splitlines()
compile_line, = [line.partition(' && ')[2] or line for line in lines if '/bisheng ' in line and
                 ' -c ' in line and 'tilexr_alltoall_urma_lr8_kernel_sst_rel.o' in line]
link_line, = [line.partition(' && ')[2] or line for line in lines if '/ld.lld ' in line and str(obj) in line]
args = shlex.split(compile_line)
assert args.count('-DTILEXR_ALLTOALL_A5_SIM_MTE_COPY=' + sys.argv[1]) == 1
assert 'tilexr_alltoall_urma_lr8_kernel' in (root / 'receipts/lr8-elf.log').read_text()
record = {'sha256': hashlib.sha256(obj.read_bytes()).hexdigest(), 'compile': args, 'link': shlex.split(link_line),
          'compiler': (root / 'receipts/compiler.log').read_text(),
          'environment': (root / 'receipts/environment.sha256').read_text()}
(root / 'receipts/sdma-build.json').write_text(json.dumps(record, indent=2))
print(json.dumps(record))
PY
