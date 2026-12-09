"""Read target capacity and saved runtimes before retargeting Gate0; no launch."""
import concurrent.futures,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import json,subprocess
from pathlib import Path
root=Path(ROOT)
r=dict(host=HOST,read_only=True,device_launch=False)
if HOST!='90.90.93.188':
 q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps({'version':1,'defaults':{'devices':list(range(16))},'environments':[{'name':HOST,'ssh':'local'}]}),capture_output=True,text=True,timeout=45)
 assert q.returncode in (0,1,3)
 d=json.loads(q.stdout)['environments'][0];r.update(occupancy=d['status'],busy_or_unknown=[x['id'] for x in d['devices'] if x['state']!='idle'])
 r['builds']={}
 for label in ['p2','p3']:
  p=root/(label+'-build-clean-v1')/'prepare-receipt.json'
  if not p.is_file():continue
  d=json.loads(p.read_text());item={k:d.get(k) for k in ['status','phase','revision']}
  runtime=d.get('runtimes',{}).get('wave',{}).get('python')
  if runtime:
   q=subprocess.run([runtime,'-c','import importlib.util,json;print(json.dumps({k:importlib.util.find_spec(k) is not None for k in ["pytest","torch","torch_npu"]}))'],capture_output=True,text=True,timeout=30)
   item['dependency_probe_exit']=q.returncode
   if q.returncode==0:item['dependencies']=json.loads(q.stdout)
  r['builds'][label]=item
 r['baseline_sources']=[]
 base=Path('/root/deepep-build-validation')
 for p in sorted(base.glob('ep16-five-bench-*/prepare-receipt.json'))[:30]:
  try:d=json.loads(p.read_text());b=d.get('runtimes',{}).get('baseline',{})
  except (ValueError,OSError):continue
  if b.get('revision')=='a58af67c438e689ee9de3e3348a3c2e519513834':r['baseline_sources'].append(dict(root=str(p.parent),source_exists=Path(b['source']).is_dir()))
 r['baseline_sources']=r['baseline_sources'][:3]
r['saved']={}
for name in ['ab-clean-receipt.json','gate0-receipt.json','source-prepare-receipt.json']:
 p=root/name
 if p.is_file():
  d=json.loads(p.read_text());row={k:d.get(k) for k in ['status','phase','active','error_type']}
  row['cases']={k:{f:v.get(f) for f in ['status','phase','active','completed']} for k,v in d.get('cases',{}).items()}
  r['saved'][name]=row
print(json.dumps(r,separators=(',',':')))
'''
def read(pair):
 host,root=pair
 q=subprocess.run([*find_ssh(host),'python3 -'],input='HOST='+repr(host)+'\nROOT='+repr(root)+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+CODE,capture_output=True,text=True,timeout=180)
 Path('retarget-'+host+'.stdout.log').write_text(q.stdout);Path('retarget-'+host+'.stderr.log').write_text(q.stderr)
 assert q.returncode==0,'Read failed; inspect preserved logs, no tests launched'
 return json.loads(q.stdout)
pairs=[('90.90.93.84','/root/deepep-build-validation/ep16-p2p3-native-host84-bs256-v1'),('90.90.93.184','/root/deepep-build-validation/ep16-p2p3-native212-host184-bs256-v1'),('90.90.93.188','/root/deepep-build-validation/ep16-gate0-baseline-p3-host188-bs256-v1')]
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:rows=list(pool.map(read,pairs))
s=json.dumps(dict(read_only=True,device_launch=False,hosts=rows),separators=(',',':'));assert len(s.encode())<=4096;print(s)
