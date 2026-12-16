"""Build only new URMA kernels on the original compatible CPU toolchain."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

payload = json.loads(sys.stdin.read())
root = Path('/dev/shm/ep-transport-4abdd6b8-v1')
base = Path('/dev/shm/ep32-urmaprobe-4abdd6b8-v1-node0')
old = json.loads((base / 'prepare.json').read_text())
assert old['status']=='PREPARED' and old['build_exit']==0
assert old['revision']=='75e09b844c59f304e5becfd04eda1f6b29910449'
root.mkdir(exist_ok=False)
for name in ['src','tmp','logs','mem']:(root/name).mkdir()
shutil.copytree(base/'src/deep_gemm',root/'src/deep_gemm',ignore=shutil.ignore_patterns('__pycache__'))
shutil.copytree((base/'site').resolve(),root/'site',ignore=shutil.ignore_patterns('__pycache__'))
for relative, content in payload['files'].items():
    p=root/'src'/relative;p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(content,encoding='utf-8',newline='\n')
(root/'cpu_check.py').write_text(payload['cpu_check'],encoding='utf-8')
mem=Path('/dev/shm/ep-mapping-4abdd6b8-v1-node0')
previous=json.loads((mem/'prepare.json').read_text())
for relative in ['tests/ep_mem_mapping_probe/kernel.asc','tests/ep_mem_mapping_probe/launcher.cpp',
                 'deep_gemm/include/deep_gemm/ep16_send.hpp']:
    assert hashlib.sha256(payload['files'][relative].encode()).hexdigest()==previous['source_sha256'][relative]
for name in ['perf.o','profile.o','launcher.so']:
    assert hashlib.sha256((mem/name).read_bytes()).hexdigest()==previous['sha256'][name]
    shutil.copyfile(mem/name,root/'mem'/name)
env=dict(os.environ,PYTHONPATH=str(root/'src')+':'+str(root/'site'),TMPDIR=str(root/'tmp'),PYTHONDONTWRITEBYTECODE='1')
command='''set -eu
source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
bash tests/ep32_urma_probe/compile.sh ../urma16 16
bash tests/ep32_urma_probe/compile.sh ../urma32 32
/usr/local/python3.12.13/bin/python3 -m unittest discover -s tests/ep32_urma_probe -p 'test_*.py'
/usr/local/python3.12.13/bin/python3 -m unittest discover -s tests/ep_mem_mapping_probe -p 'test_*.py'
'''
with (root/'logs/build.log').open('x') as log:
    r=subprocess.run(['bash','-c',command],cwd=root/'src',env=env,stdout=log,stderr=subprocess.STDOUT,timeout=180)
record=dict(revision=payload['revision'],native_binary_revision=old['revision'],build_exit=r.returncode,
            npu_started=False,status='BUILD_FAILED',root=str(root))
if r.returncode==0:
    files=[p for mode in ['mem','urma16','urma32'] for p in (root/mode).glob('*') if p.suffix in ['.o','.so']]
    files += list((root/'src/deep_gemm').glob('_C*.so'))
    record['binary_sha256']={str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    assert len(list((root/'src/deep_gemm').glob('_C*.so')))==1
    for mode in ['mem','urma16','urma32']:
        p=root/mode/'manifest.json'
        m=json.loads(p.read_text()) if p.exists() else {}
        m.update(revision=payload['revision'],native_binary_revision=old['revision'],transport='mem' if mode=='mem' else 'urma')
        p.write_text(json.dumps(m,indent=2))
    record['status']='BUILT'
else:
    record['errors']=[s[:400] for s in (root/'logs/build.log').read_text(errors='replace').splitlines() if 'error' in s.lower()][-8:]
(root/'manifest.json').write_text(json.dumps(record,indent=2))
print(json.dumps(record))
sys.exit(r.returncode)
