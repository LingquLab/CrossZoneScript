"""Build the pinned layout comparison, then gate and run the 16-card case once."""
import base64
import json
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'ep16_smoke'))
from auth import run_jump

folder = Path(__file__).parent
revision = '6c9b9f958487f308b5b5c06731c35eef2c19d862'
clone = Path(tempfile.mkdtemp(prefix='mem-mapping-'))
git = ['git','-c','core.autocrlf=false','-c','core.eol=lf']
r = subprocess.run(git + ['clone','--depth','1','--branch','feat/ep32-mem-destination-probe',
    'https://github.com/WUHUastronaut/DeepGEMM-Ascend-public.git',str(clone)],capture_output=True,timeout=120)
assert r.returncode == 0, 'Layout source clone failed'
if subprocess.check_output(['git','rev-parse','HEAD'],cwd=clone,text=True).strip() != revision:
    r = subprocess.run(git + ['fetch','--depth','1','origin',revision],cwd=clone,capture_output=True,timeout=120)
    assert r.returncode == 0, 'Pinned layout source fetch failed'
    r = subprocess.run(git + ['checkout','--detach',revision],cwd=clone,capture_output=True,timeout=30)
    assert r.returncode == 0, 'Pinned layout checkout failed'
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=clone,text=True).strip() == revision
files = {str(p.relative_to(clone)).replace('\\','/'):p.read_text(encoding='utf-8')
         for p in (clone / 'tests/ep_mem_mapping_probe').iterdir() if p.is_file()}
header = 'deep_gemm/include/deep_gemm/ep16_send.hpp'
files[header] = (clone / header).read_text(encoding='utf-8')
assert '\r' not in files['tests/ep_mem_mapping_probe/compile.sh']
for name, content in files.items():
    if name.endswith('.py'):
        compile(content, name, 'exec')
node64 = base64.b64encode((folder / 'prepare_node.py').read_bytes()).decode()
remote = '''import concurrent.futures,json,shlex,subprocess
from pathlib import Path
node64=NODE64
payload=PAYLOAD
stage=Path('/dev/shm/ep-mapping-prepare-4abdd6b8-v1');stage.mkdir(exist_ok=False)
def prepare(i):
 code='import base64;exec(base64.b64decode('+repr(node64)+'))'
 command='docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -c '+shlex.quote(code)+' '+str(i)
 r=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(57+i),command],input=payload,capture_output=True,text=True,timeout=230)
 (stage/('node%d.stdout.log'%i)).write_text(r.stdout)
 (stage/('node%d.stderr.log'%i)).write_text(r.stderr)
 row=json.loads(r.stdout) if r.stdout.strip() else dict(node=i,status='MISSING_RECEIPT')
 row['remote_exit']=r.returncode
 return row
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
 rows=list(pool.map(prepare,[0,1]))
result=dict(nodes=rows,npu_started=False,all_prepared=all(r['status']=='PREPARED' and r['remote_exit']==0 for r in rows))
(stage/'result.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result))
'''.replace('NODE64',repr(node64)).replace('PAYLOAD',repr(json.dumps(dict(revision=revision,files=files))))
compile(remote, 'cpu_staging', 'exec')
record = json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=280))
destination = Path('D:/project/moegaMoePod/benchMark测试/ep-mapping-20261216')
destination.mkdir(parents=True,exist_ok=True)
(destination / 'prepare.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
if not record['all_prepared']:
    print(json.dumps(record))
    raise SystemExit(1)
# An unknown prior controller state blocks NPU launch; never overlap a failed run.
check = '''import json
from pathlib import Path
for name in ['ep32-controller-4abdd6b8-urma-v1','ep32-controller-4abdd6b8-urma-v2']:
 root=Path('/dev/shm')/name
 if not root.exists():continue
 p=root/'result.json'
 assert p.exists(),'Prior controller has no terminal receipt: '+name
 r=json.loads(p.read_text())
 if r.get('npu_started'):
  assert len(r.get('cleanup',[]))==4 and all(n['owned_remaining']==0 for n in r['cleanup'])
  assert all(n.get('status') in ['EXITED','LAUNCH_FAILED'] for n in r['states'])
print(json.dumps(dict(prior_runs_closed=True)))
'''
assert json.loads(run_jump('python3 -',input_data=check.encode(),timeout=30))['prior_runs_closed']
runpy.run_path(str(folder / 'run_green.py'),run_name='__main__')
