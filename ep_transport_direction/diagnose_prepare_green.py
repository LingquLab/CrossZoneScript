"""Read CPU preparation receipts only; no build, deployment, cleanup or NPU use."""
import base64
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'ep16_smoke'))
from auth import run_jump

node='''import json
from pathlib import Path
import sys
suffix=int(sys.argv[1])
root=Path(('/tmp' if suffix in (55,56) else '/dev/shm')+'/ep-transport-4abdd6b8-v1')
record=dict(host='7.248.102.'+str(suffix),root_exists=root.exists(),read_only=True,npu_started=False)
for name in ['prepare.json','manifest.json','runtime_preflight.json']:
 p=root/name
 if p.exists():
  r=json.loads(p.read_text())
  record[name]={k:r[k] for k in ['revision','native_binary_revision','status','build_exit','cpu_preflight_exit','errors','sdk','python','packages','exit'] if k in r}
record['artifacts']={mode:sorted(p.name for p in (root/mode).glob('*') if p.is_file()) for mode in ['mem','urma16','urma32']}
for name in ['build.log','cpu-preflight.stderr.log','cpu-preflight.stdout.log']:
 p=root/'logs'/name
 if p.exists():
  lines=p.read_text(errors='replace').splitlines()
  errors=[l[:450] for l in lines if any(w in l.lower() for w in ['error','failed','exception','not found','traceback'])]
  record[name]=dict(bytes=p.stat().st_size,errors=errors[-8:],tail=[l[:450] for l in lines[-8:]] if errors else [])
print(json.dumps(record))
'''
node64=base64.b64encode(node.encode()).decode()
remote='''import concurrent.futures,json,shlex,subprocess
from pathlib import Path
stage=Path('/dev/shm/ep-transport-prepare-4abdd6b8-v1')
record=dict(read_only=True,npu_started=False,stage_exists=stage.exists())
p=stage/'result.json'
if p.exists():record['receipt']=json.loads(p.read_text())
for name in ['build.stdout.log','build.stderr.log']:
 p=stage/name
 if p.exists():
  text=p.read_text(errors='replace')
  try:record[name]=json.loads(text)
  except ValueError:record[name]=dict(bytes=len(text.encode()),tail=[s[:450] for s in text.splitlines()[-6:]])
node64=NODE64
def read(suffix):
 container='deepep_test_zzy' if suffix in (55,56) else 'deepep_test'
 python='/usr/local/python3.12.16/bin/python3' if suffix in (55,56) else '/usr/local/python3.12.13/bin/python3'
 code='import base64;exec(base64.b64decode('+repr(node64)+'))'
 command=shlex.join(['docker','exec',container,python,'-c',code,str(suffix)])
 p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(suffix),command],capture_output=True,text=True,timeout=30)
 if p.returncode:return dict(host='7.248.102.'+str(suffix),reader_exit=p.returncode,error_tail=[s[:450] for s in p.stderr.splitlines()[-3:]])
 return json.loads(p.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:record['nodes']=list(pool.map(read,[57,58,55,56]))
print(json.dumps(record))
'''.replace('NODE64',repr(node64))
compile(remote,'read_cpu_receipts','exec')
record=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=65))
destination=Path('D:/project/moegaMoePod/benchMark测试/transport-direction-20261216')
destination.mkdir(parents=True,exist_ok=True)
(destination/'diagnose-prepare-v2.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
record['evidence_saved']=str(destination/'diagnose-prepare-v2.json')
print(json.dumps(record))
