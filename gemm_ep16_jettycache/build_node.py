"""在私有源码副本重编最新原生扩展与设备 kernel，不初始化 NPU。"""
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tarfile

revision='1df84331f0cb5349e7944068a254dc84d6bbf58a'
root=Path('/dev/shm/gemm-ep16-jettycache-build-4abdd6b8-v1')
root.mkdir(exist_ok=False)
for name in ['src','tmp','logs']:(root/name).mkdir()
with tarfile.open(fileobj=io.BytesIO(sys.stdin.buffer.read()),mode='r:') as archive:
    archive.extractall(root/'src',filter='data')
base=Path('/dev/shm/ep16-send-4abdd6b8-v1-node0')
assert (base/'revision.txt').read_text().strip()=='45eeffdc144a182250ca12b277b474cebe62fed2'
(root/'site').symlink_to((base/'site').resolve(),target_is_directory=True)
for name in ['deep-jit','magic_enum']:
    donor=base/'src/third-party'/name
    target=root/'src/third-party'/name
    assert donor.is_dir() and (donor/'include').is_dir()
    if target.exists():
        assert target.is_dir() and not any(target.iterdir());target.rmdir()
    target.parent.mkdir(parents=True,exist_ok=True)
    shutil.copytree(donor,target,ignore=shutil.ignore_patterns('.git','__pycache__'))
(root/'revision.txt').write_text(revision)
assert not list((root/'src/deep_gemm').glob('_C*.so'))
environment=dict(os.environ,TMPDIR=str(root/'tmp'),PYTHONDONTWRITEBYTECODE='1',MAX_JOBS='1',DG_USE_LOCAL_VERSION='0',
                 PYTHONPATH=str(root/'src')+':'+str(root/'site'),
                 TILEXR_TEST_RUN_ID='gemm-ep16-jettycache-cpu-build',MEGAMOE_TEST_ROOT=str(root))
command='''set -eu
source /usr/local/Ascend/cann-9.3.0.P257/set_env.sh
toolchain="$ASCEND_HOME_PATH/tools/hcc/bin/$(uname -m)-target-linux-gnu"
export CXX="$toolchain-g++" CC="$toolchain-gcc"
export CPATH="${CPATH:+$CPATH:}/usr/include"
nice -n 12 /usr/local/python3.12.13/bin/python3 setup.py build_ext --inplace
stdlib=$("$CXX" -print-file-name=libstdc++.so.6)
export LD_LIBRARY_PATH="$(dirname "$stdlib"):$LD_LIBRARY_PATH"
bash tests/ep16_send/compile.sh
/usr/local/python3.12.13/bin/python3 -c 'import deep_gemm,tilexr.clock;from deep_gemm import _C;assert hasattr(_C,"_ep16_send")'
/usr/local/python3.12.13/bin/python3 -m unittest discover -s tests/ep16_send -p test_cpu.py -v
/usr/local/python3.12.13/bin/python3 tests/ep16_send/run.py --dry-run --output unused-cpu-only
'''
with (root/'logs/build.log').open('x') as log:
    process=subprocess.Popen(['bash','-c',command],cwd=root/'src',env=environment,stdout=log,stderr=subprocess.STDOUT,start_new_session=True)
    try:code=process.wait(timeout=700)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid,signal.SIGTERM)
        try:process.wait(timeout=5)
        except subprocess.TimeoutExpired:os.killpg(process.pid,signal.SIGKILL);process.wait(timeout=5)
        code=124
record=dict(revision=revision,root=str(root),build_exit=code,npu_started=False,status='BUILD_FAILED',native_rebuilt=True)
if code==0:
    extensions=list((root/'src/deep_gemm').glob('_C*.so'));assert len(extensions)==1
    digest=hashlib.sha256(extensions[0].read_bytes()).hexdigest()
    assert digest!='65a2ce0b23353d1dcf93add190c8a5fb63e4e1d2588ef47bbc6ecc0b8a674b18'
    record.update(status='PREPARED',extension_sha256=digest,
                  source_sha256={name:hashlib.sha256((root/'src'/name).read_bytes()).hexdigest() for name in
                     ['csrc/backends/urma.hpp','csrc/apis/mega_moe.hpp','deep_gemm/include/deep_gemm/ep16_send.hpp']})
else:
    lines=(root/'logs/build.log').read_text(errors='replace').splitlines()
    record['errors']=[s[:400] for s in lines if any(w in s for w in ['error:','Error:','not found','No such file'])][-8:]
(root/'prepare.json').write_text(json.dumps(record,indent=2))
print(json.dumps(record))
raise SystemExit(0 if record['status']=='PREPARED' else 1)
