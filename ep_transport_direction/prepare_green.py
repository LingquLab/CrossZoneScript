"""CPU-only build and private runtime compatibility checks for direction tests."""
import base64
import json
from pathlib import Path
import subprocess
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'ep16_smoke'))
from auth import run_jump

folder=Path(__file__).parent
revision='ca9264f1e74a9bc1042224062d81888811d81e5b'
native_revision='75e09b844c59f304e5becfd04eda1f6b29910449'
clone=Path(tempfile.mkdtemp(prefix='transport-direction-'))
git=['git','-c','core.autocrlf=false','-c','core.eol=lf']
r=subprocess.run(git+['clone','--depth','1','--branch','feat/ep32-mem-destination-probe',
 'https://github.com/WUHUastronaut/DeepGEMM-Ascend-public.git',str(clone)],capture_output=True,timeout=120)
assert r.returncode==0,'Public probe clone failed'
if subprocess.check_output(['git','rev-parse','HEAD'],cwd=clone,text=True).strip()!=revision:
 r=subprocess.run(git+['fetch','--depth','1','origin',revision],cwd=clone,capture_output=True,timeout=120)
 assert r.returncode==0
 r=subprocess.run(git+['checkout','--detach',revision],cwd=clone,capture_output=True,timeout=30)
 assert r.returncode==0
# These tree IDs were checked in blue against both the native build revision
# and this exact public probe revision. No second network fetch is needed.
expected_native_trees = {
 'csrc':'f869ca7cf7e7b4cb4e8af02032015360ddb4e48b',
 'deep_gemm':'a768d25da1c8b504cd71e4d005c55b39bacf12f9',
}
for directory, expected in expected_native_trees.items():
 actual=subprocess.check_output(git+['rev-parse',revision+':'+directory],cwd=clone,text=True).strip()
 assert actual==expected, 'Native source tree changed: '+directory
files={}
for subdir in ['tests/ep_mem_mapping_probe','tests/ep32_urma_probe']:
 for p in (clone/subdir).iterdir():
  if p.is_file():files[str(p.relative_to(clone)).replace('\\','/')]=p.read_text(encoding='utf-8')
header='deep_gemm/include/deep_gemm/ep16_send.hpp';files[header]=(clone/header).read_text(encoding='utf-8')
for name,content in files.items():
 if name.endswith('.py'):compile(content,name,'exec')
payload=json.dumps(dict(revision=revision,files=files,cpu_check=(folder/'cpu_check.py').read_text()))
build64=base64.b64encode((folder/'build_node.py').read_bytes()).decode()
deploy64=base64.b64encode((folder/'deploy_node.py').read_bytes()).decode()
remote='''import base64,concurrent.futures,json,shlex,subprocess
from pathlib import Path
stage=Path('/dev/shm/ep-transport-prepare-4abdd6b8-v1');stage.mkdir(exist_ok=False)
build64=BUILD64
deploy64=DEPLOY64
payload=PAYLOAD
code='import base64;exec(base64.b64decode('+repr(build64)+'))'
cmd='docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -c '+shlex.quote(code)
r=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.57',cmd],input=payload,capture_output=True,text=True,timeout=220)
(stage/'build.stdout.log').write_text(r.stdout);(stage/'build.stderr.log').write_text(r.stderr)
try:build=json.loads(r.stdout)
except ValueError:build=dict(status='NO_BUILD_RECEIPT',remote_exit=r.returncode,errors=r.stderr.splitlines()[-4:])
if r.returncode or build.get('status')!='BUILT':
 print(json.dumps(dict(npu_started=False,build=build)))
 raise SystemExit(1)
export="""from pathlib import Path
import sys,tarfile
root=Path('/dev/shm/ep-transport-4abdd6b8-v1')
with tarfile.open(fileobj=sys.stdout.buffer,mode='w|gz',dereference=True) as archive:
 for name in ['src','site','mem','urma16','urma32','manifest.json','cpu_check.py']:
  archive.add(root/name,arcname=name)
"""
r=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.57',
 'docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -'],input=export.encode(),capture_output=True,timeout=70)
assert r.returncode==0,'Private prepared runtime packaging failed'
bundle=r.stdout
(stage/'bundle.tgz').write_bytes(bundle)
def deploy(suffix):
 container='deepep_test_zzy' if suffix in (55,56) else 'deepep_test'
 python='/usr/local/python3.12.16/bin/python3' if suffix in (55,56) else '/usr/local/python3.12.13/bin/python3'
 code='import base64;exec(base64.b64decode('+repr(deploy64)+'))'
 cmd='docker exec -i '+container+' '+python+' -c '+shlex.quote(code)+' '+str(suffix)
 p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(suffix),cmd],
  input=b'' if suffix==57 else bundle,capture_output=True,timeout=95)
 (stage/('deploy-%d.stdout.log'%suffix)).write_bytes(p.stdout)
 (stage/('deploy-%d.stderr.log'%suffix)).write_bytes(p.stderr)
 try:row=json.loads(p.stdout)
 except ValueError:row=dict(host='7.248.102.'+str(suffix),status='MISSING_RECEIPT',errors=p.stderr.decode(errors='replace').splitlines()[-4:])
 row['remote_exit']=p.returncode
 return row
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(deploy,[57,58,55,56]))
result=dict(npu_started=False,build=build,nodes=rows,all_prepared=all(r.get('status')=='PREPARED' and r['remote_exit']==0 for r in rows))
(stage/'result.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result))
'''.replace('BUILD64',repr(build64)).replace('DEPLOY64',repr(deploy64)).replace('PAYLOAD',repr(payload))
compile(remote,'cpu_build_and_distribution','exec')
record=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=420))
destination=Path('D:/project/moegaMoePod/benchMark测试/transport-direction-20261216')
destination.mkdir(parents=True,exist_ok=True)
(destination/'prepare-v1.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
record['evidence_saved']=str(destination/'prepare-v1.json')
print(json.dumps(record))
if not record.get('all_prepared'):raise SystemExit(1)
