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
revision = '2affd6e8aa9e442d96bbd6bc5e13960eadfea4be'
check = """import concurrent.futures,json,shlex,subprocess
from pathlib import Path
p=Path('/dev/shm/ep-mapping-controller-4abdd6b8-v1/result.json')
assert p.exists(),'Prior mapping controller lacks a final receipt'
r=json.loads(p.read_text())
assert r['phase']=='FINISHED' and all(s.get('status')=='EXITED' for s in r['states'])
assert len(r['cleanup'])==2 and all(s['owned_remaining']==0 for s in r['cleanup'])
code="from pathlib import Path;import json;rows=[]\nfor p in Path('/proc').iterdir():\n if not p.name.isdigit():continue\n try:e=dict(v.split(b'=',1) for v in (p/'environ').read_bytes().split(b'\\0') if b'=' in v)\n except OSError:continue\n if e.get(b'TILEXR_TEST_RUN_ID') in [b'ep16-4abdd6b8-mapping-v1',b'ep32-4abdd6b8-urma-v1',b'ep32-4abdd6b8-urma-v2']:rows.append(int(p.name))\nprint(json.dumps(rows))"
def inspect(i):
 x=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(57+i),'python3 -c '+shlex.quote(code)],capture_output=True,text=True,timeout=20)
 assert x.returncode==0
 assert not json.loads(x.stdout),'Prior owned processes remain'
 return dict(node=i,owned_remaining=0)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(inspect,[0,1]))
assert not Path('/dev/shm/ep-tilexr-foundation-controller-4abdd6b8-v1').exists(),'New controller already exists; do not replay'
print(json.dumps(dict(prior_runs_closed=True,nodes=rows)))
"""
prior=json.loads(run_jump('python3 -',input_data=check.encode(),timeout=40))
assert prior['prior_runs_closed']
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
stage=Path('/dev/shm/ep-tilexr-foundation-prepare-4abdd6b8-v1');stage.mkdir(exist_ok=False)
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
destination = Path('D:/project/moegaMoePod/benchMark测试/ep-tilexr-foundation-20261216')
destination.mkdir(parents=True,exist_ok=True)
(destination / 'prepare.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
if not record['all_prepared']:
    print(json.dumps(record))
    raise SystemExit(1)
runpy.run_path(str(folder / 'run_green.py'),run_name='__main__')
