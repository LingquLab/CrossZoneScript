"""Read .184 current availability and preserve .84 prepared/waiting state."""
import concurrent.futures,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import json,subprocess
from pathlib import Path
q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps({'version':1,'defaults':{'devices':list(range(16))},'environments':[{'name':HOST,'ssh':'local'}]}),capture_output=True,text=True,timeout=45)
assert q.returncode in (0,1,3)
d=json.loads(q.stdout)['environments'][0];r=dict(host=HOST,read_only=True,device_launch=False,status=d['status'],busy_or_unknown=[x['id'] for x in d['devices'] if x['state']!='idle'])
if HOST.endswith('.84'):
 root=Path('/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1')
 state=json.loads((root/'ab-clean-receipt.json').read_text());r['ab']={k:state.get(k) for k in ['status','phase']};r['case_states']={k:dict(status=v.get('status'),active=v.get('active'),device_launch=v.get('device_launch'),completed=v.get('completed')) for k,v in state['cases'].items()}
 r['builds']={}
 for label in ['p2','p3']:
  p=json.loads((root/(label+'-build-clean-v1')/'prepare-receipt.json').read_text());r['builds'][label]={k:p.get(k) for k in ['status','phase','revision']}
else:
 root=Path('/root/deepep-build-validation/ep16-p2p3-native212-host184-bs256-v1')
 r['source_and_sdk_ready']=(root/'transfer-receipt.json').is_file()
 r['ab_exists']=(root/'ab-receipt.json').exists()
text=json.dumps(r,separators=(',',':'));assert len(text.encode())<=1800;print(text)
'''
def read(host):
 q=subprocess.run([*find_ssh(host),'python3 -'],input='HOST='+repr(host)+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+CODE,capture_output=True,text=True,timeout=90)
 Path('now-'+host+'.stdout.log').write_text(q.stdout);Path('now-'+host+'.stderr.log').write_text(q.stderr)
 assert q.returncode==0,'Current availability read failed; preserve logs'
 return json.loads(q.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(read,['90.90.93.184','90.90.93.84']))
text=json.dumps(dict(read_only=True,device_launch=False,test_reexecuted=False,hosts=rows),separators=(',',':'));assert len(text.encode())<=4096;print(text)
