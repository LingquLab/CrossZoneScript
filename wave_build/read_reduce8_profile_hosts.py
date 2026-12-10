"""Read occupancy only on authorized hosts; do not launch or stop tests."""
import concurrent.futures,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
checker=(HERE/'check_npu_status.py').read_text()
def read(host):
 code='CHECKER='+repr(checker)+'\nHOST='+repr(host)+'\n'+'''import json,subprocess
inventory=dict(version=1,defaults=dict(devices=list(range(16))),environments=[dict(name=HOST,ssh='local')])
q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps(inventory),capture_output=True,text=True,timeout=45)
assert q.returncode in (0,1,3)
v=json.loads(q.stdout)['environments'][0]
print(json.dumps(dict(host=HOST,status=v['status'],busy_or_unknown=[d['id'] for d in v['devices'] if d.get('state')!='idle'])))
'''
 q=subprocess.run([*find_ssh(host),'python3 -'],input=code,capture_output=True,text=True,timeout=90)
 Path('profile-admission-'+host.rsplit('.',1)[1]+'.stderr.log').write_text(q.stderr)
 assert q.returncode==0,'Read-only occupancy query failed'
 return json.loads(q.stdout)
if __name__=='__main__':
 with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(read,['90.90.93.84','90.90.93.188']))
 print(json.dumps(dict(read_only=True,device_launch=False,hosts=rows)))
