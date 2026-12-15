"""Build candidate in an independent deployment and stage its MEM diagnostic copy."""
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile

index=int(sys.argv[1])
revision="06119310c538238df262411674b6ff2b75998699"
root=Path("/dev/shm/ep16-endpoint-fix-4abdd6b8-v1-node"+str(index))
base=Path("/dev/shm/ep16-send-4abdd6b8-v1-node"+str(index))
root.mkdir(exist_ok=False)
source=root/"src";source.mkdir()
with tarfile.open(fileobj=io.BytesIO(sys.stdin.buffer.read())) as tar:
    tar.extractall(source,filter="data")
for name in ["tmp","logs"]:(root/name).mkdir()
(root/"site").symlink_to(base/"site",target_is_directory=True)
(root/"revision.txt").write_text(revision)
for name in ["deep-jit","magic_enum"]:
    donor=base/"src/third-party"/name
    target=source/"third-party"/name
    if target.is_dir() and not any(target.iterdir()):target.rmdir()
    target.symlink_to(donor,target_is_directory=True)
env=dict(os.environ,TMPDIR=str(root/"tmp"),PYTHONDONTWRITEBYTECODE="1",MAX_JOBS="1",
 DG_USE_LOCAL_VERSION="0",PYTHONPATH=str(source)+":"+str(root/"site"),
 MEGAMOE_TEST_RUN_ID="ep16-endpoint-fix-prepare",MEGAMOE_TEST_ROOT=str(root))
command="""set -e
source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
toolchain="$ASCEND_HOME_PATH/tools/hcc/bin/$(uname -m)-target-linux-gnu"
export CXX="$toolchain-g++" CC="$toolchain-gcc"
export CPATH="${CPATH:+$CPATH:}/usr/include"
nice -n 12 /usr/local/python3.12.13/bin/python3 setup.py build_ext --inplace
stdlib=$("$CXX" -print-file-name=libstdc++.so.6)
export LD_LIBRARY_PATH="$(dirname "$stdlib"):$LD_LIBRARY_PATH"
exec /usr/local/python3.12.13/bin/python3 -c 'import deep_gemm,json;from deep_gemm import _C;print(json.dumps(dict(extension=_C.__file__,send=hasattr(_C,"_ep16_send"))))'
"""
command=command.replace("\$","$")
log=root/"logs/build.log"
with log.open("w") as stream:
    r=subprocess.run(["bash","-c",command],cwd=source,env=env,stdout=stream,
                     stderr=subprocess.STDOUT,timeout=650,start_new_session=True)
result=dict(node=index,root=str(root),revision=revision,build_exit=r.returncode)
if r.returncode:
    result["errors"]=[s[:350] for s in log.read_text(errors="replace").splitlines() if "error" in s.lower()][-8:]
else:
    result["extension"]=[dict(path=str(p),sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in (source/"deep_gemm").glob("_C*.so")]
    result["status"]="PREPARED"
    (root/"runtime_preflight.json").write_text(json.dumps(dict(exit=0,revision=revision)))
    # Preserve the candidate benchmark header and use an independent copy for probes.
    probe=Path("/dev/shm/ep16-endpoint-fix-probe-4abdd6b8-v1-node"+str(index))
    probe.mkdir(exist_ok=False);(probe/"src").mkdir()
    shutil.copytree(source/"deep_gemm",probe/"src/deep_gemm")
    for name in ["tmp","logs"]:(probe/name).mkdir()
    (probe/"site").symlink_to(base/"site",target_is_directory=True)
    (probe/"revision.txt").write_text(revision)
    (probe/"runtime_preflight.json").write_text(json.dumps(dict(exit=0,revision=revision)))
    existing=Path("/dev/shm/ep16-memprobe-4abdd6b8-v1-node"+str(index))
    for relative in ["src/probe_runner.py","src/deep_gemm/include/deep_gemm/ep16_send.hpp"]:
        shutil.copy2(existing/relative,probe/relative)
    result["probe_root"]=str(probe)
(root/"prepare.json").write_text(json.dumps(result,indent=2))
print(json.dumps(result))
