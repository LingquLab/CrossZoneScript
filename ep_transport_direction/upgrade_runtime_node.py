"""Stage the corrected verifier separately; reuse all verified native binaries."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

suffix=int(sys.argv[1]);assert suffix in (57,58)
payload=json.loads(sys.stdin.read())
base=Path('/dev/shm/ep-transport-4abdd6b8-v1')
root=Path('/dev/shm/ep-transport-4abdd6b8-v2')
old=json.loads((base/'manifest.json').read_text())
assert old['status']=='BUILT' and old['revision']=='ca9264f1e74a9bc1042224062d81888811d81e5b'
for relative in ['tests/ep32_urma_probe/kernel.asc','tests/ep32_urma_probe/launcher.cpp',
                 'tests/ep_mem_mapping_probe/kernel.asc','tests/ep_mem_mapping_probe/launcher.cpp',
                 'deep_gemm/include/deep_gemm/ep16_send.hpp']:
    assert hashlib.sha256((base/'src'/relative).read_bytes()).hexdigest()==hashlib.sha256(payload['files'][relative].encode()).hexdigest(), 'Compiled input changed: '+relative
root.mkdir(exist_ok=False)
for folder in ['src','site','mem','urma16','urma32']:
    shutil.copytree(base/folder,root/folder,ignore=shutil.ignore_patterns('__pycache__'))
for folder in ['tmp','logs']:(root/folder).mkdir()
shutil.copyfile(base/'cpu_check.py',root/'cpu_check.py')
for relative,content in payload['files'].items():
    p=root/'src'/relative;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(content,encoding='utf-8',newline='\n')
for name,expected in old['binary_sha256'].items():
    assert hashlib.sha256((root/name).read_bytes()).hexdigest()==expected
manifest=dict(old,revision=payload['revision'],root=str(root),compiled_binary_source_revision=old['revision'])
(root/'manifest.json').write_text(json.dumps(manifest,indent=2))
for folder in ['mem','urma16','urma32']:
    p=root/folder/'manifest.json';m=json.loads(p.read_text())
    m.update(revision=payload['revision'],compiled_binary_source_revision=old['revision'])
    p.write_text(json.dumps(m,indent=2))
env=dict(os.environ,PYTHONPATH=str(root/'src')+':'+str(root/'site'),TMPDIR=str(root/'tmp'),PYTHONDONTWRITEBYTECODE='1')
command='''set -eu
source /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
toolchain="$ASCEND_HOME_PATH/tools/hcc/bin/$(uname -m)-target-linux-gnu"
stdlib=$("$toolchain-g++" -print-file-name=libstdc++.so.6)
export LD_LIBRARY_PATH="$(dirname "$stdlib"):$LD_LIBRARY_PATH"
/usr/local/python3.12.13/bin/python3 -m unittest discover -s tests/ep32_urma_probe -p 'test_*.py'
exec /usr/local/python3.12.13/bin/python3 ../cpu_check.py ..
'''
p=subprocess.run(['bash','-c',command],cwd=root/'src',env=env,capture_output=True,text=True,timeout=70)
(root/'logs/upgrade-cpu.stdout.log').write_text(p.stdout)
(root/'logs/upgrade-cpu.stderr.log').write_text(p.stderr)
record=dict(host='7.248.102.'+str(suffix),root=str(root),revision=payload['revision'],npu_started=False,
            status='PREPARED' if p.returncode==0 else 'PREPARE_FAILED',cpu_preflight_exit=p.returncode,binaries_reused=True)
if p.returncode==0:
    record.update(json.loads(p.stdout.splitlines()[-1]))
    (root/'revision.txt').write_text(payload['revision'])
    (root/'runtime_preflight.json').write_text(json.dumps(dict(exit=0,mode='CPU_ONLY')))
else:record['errors']=p.stderr.splitlines()[-8:]
(root/'prepare.json').write_text(json.dumps(record,indent=2))
print(json.dumps(record))
sys.exit(p.returncode)
