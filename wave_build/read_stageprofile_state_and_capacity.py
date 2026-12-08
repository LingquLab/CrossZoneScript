"""Read saved BS512 execution and current occupancy of the three authorized hosts."""
import concurrent.futures,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CHECKER=(HERE/'check_npu_status.py').read_text()
CODE=r'''
import json,subprocess
from pathlib import Path
inventory={'version':1,'defaults':{'devices':list(range(16))},'environments':[{'name':HOST,'ssh':'local'}]}
q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps(inventory),capture_output=True,text=True,timeout=45)
assert q.returncode in (0,1,3)
d=json.loads(q.stdout)['environments'][0]
result=dict(host=HOST,read_only=True,device_launch=False,occupancy=d)
if HOST=='90.90.93.81':
 root=Path('/root/deepep-build-validation/ep16-wave-stageprofile-772ff7d-host81-bs512-v1')
 state=json.loads((root/'benchmark-receipt.json').read_text())
 result['benchmark']={k:state.get(k) for k in ['status','phase','active','device_launch','results','runs','current_occupancy','correctness']}
 for v in (result['benchmark'].get('correctness') or {}).values():v.pop('model_errors',None)
print(json.dumps(result,separators=(',',':')))
'''
def read(host):
 code='HOST='+repr(host)+'\nCHECKER='+repr(CHECKER)+'\n'+CODE
 q=subprocess.run([*find_ssh(host),'python3 -'],input=code,capture_output=True,text=True,timeout=90)
 Path('capacity-'+host+'.stdout.log').write_text(q.stdout)
 Path('capacity-'+host+'.stderr.log').write_text(q.stderr)
 assert q.returncode==0,'Saved diagnostic failed; inspect local log'
 return json.loads(q.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
 rows=list(pool.map(read,['90.90.93.81','90.90.93.79','90.90.93.188']))
print(json.dumps(dict(read_only=True,device_launch=False,test_reexecuted=False,environments=rows),separators=(',',':')))
