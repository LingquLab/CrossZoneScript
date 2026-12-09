"""No device launches: .81 health evidence and .84/.188 Gate0 availability."""
import concurrent.futures,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import datetime,json,re,subprocess
from pathlib import Path
r=dict(host=HOST,read_only=True,device_launch=False,checked_at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat())
q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps({'version':1,'defaults':{'devices':list(range(16))},'environments':[{'name':HOST,'ssh':'local'}]}),capture_output=True,text=True,timeout=45)
assert q.returncode in (0,1,3);s=json.loads(q.stdout)['environments'][0];r['occupancy']=dict(status=s['status'],busy_or_unknown=[d['id'] for d in s['devices'] if d['state']!='idle'])
if HOST.endswith('.81'):
 root=Path('/root/deepep-build-validation/ep16-wave-p3-gate0-b9eaad1-host81-bs256-v1');r['health_queries']=[]
 # Query installed help first; unsupported optional selectors remain explicit.
 helpq=subprocess.run(['npu-smi','info','-h'],capture_output=True,text=True,timeout=15)
 helptext=helpq.stdout+helpq.stderr
 (root/'npu-info-help.txt').write_text(helptext)
 for selector in ['health','temp','power','freq','current-fault-event']:
  if selector not in helptext:r['health_queries'].append(dict(type=selector,status='NOT_ADVERTISED'));continue
  q=subprocess.run(['npu-smi','info','-t',selector,'-i','6'],capture_output=True,text=True,timeout=15)
  (root/('device6-'+selector+'.txt')).write_text(q.stdout+q.stderr)
  lines=[s.strip()[:120] for s in q.stdout.splitlines() if s.strip()]
  # Preserve raw units/labels; do not infer hardware health from one layout.
  useful=[s for s in lines if not set(s)<=set('+-| ')][-6:]
  r['health_queries'].append(dict(type=selector,exit_code=q.returncode,raw=useful[:4]))
 for selector in ['port','link','hccs','roce']:
  if selector not in helptext:continue
  r['port_selector_advertised']=selector
  q=subprocess.run(['npu-smi','info','-t',selector,'-i','6'],capture_output=True,text=True,timeout=15)
  (root/('device6-'+selector+'.txt')).write_text(q.stdout+q.stderr)
  r['port_query']=dict(type=selector,exit_code=q.returncode,raw=[s.strip()[:120] for s in q.stdout.splitlines() if s.strip()][-4:]);break
 q=subprocess.run(['dmesg','--level=err,warn','--since','2026-12-09 16:15:00','--until','2026-12-09 16:30:00'],capture_output=True,text=True,timeout=15)
 (root/'system-errors-window.txt').write_text(q.stdout+q.stderr)
 lines=[s[:200] for s in q.stdout.splitlines() if any(k in s.lower() for k in ['ascend','npu','hcc','urma','udma','pcie','iommu','aer','fault','ecc'])]
 r['system_log']=dict(exit_code=q.returncode,matches=len(lines),first_errors=lines[:2])
else:
 root=Path('/root/deepep-build-validation');r['cann']=[str(p.resolve()) for p in [Path('/usr/local/Ascend/cann-9.3.0'),Path('/usr/local/Ascend/cann-9.2.T101'),Path('/usr/local/Ascend/ascend-toolkit/latest')] if (p/'set_env.sh').is_file()]
 if HOST.endswith('.84'):
  base=root/'ep16-p2p3-native-host84-bs256-v1';r['p3_prepared']=(base/'p3-build-clean-v1/prepare-receipt.json').is_file()
  for f in [base/'ab-clean-receipt.json',base/'p3-case/benchmark-receipt.json']:
   if f.is_file():
    d=json.loads(f.read_text());assert d.get('active') is None
    r[f.parent.name+'_'+f.name]=dict(status=d['status'],active=d.get('active'))
 if HOST.endswith('.188'):
  prior=root/'ep16-five-bench-f2d2240-host188-bs512-v1';r['historical_runtime_available']=(prior/'prepare-receipt.json').is_file()
text=json.dumps(r,separators=(',',':'));assert len(text.encode())<=2700
print(text)
'''
def read(host):
 q=subprocess.run([*find_ssh(host),'python3 -'],input='HOST='+repr(host)+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+CODE,capture_output=True,text=True,timeout=180)
 Path('retarget-'+host+'.stdout.log').write_text(q.stdout);Path('retarget-'+host+'.stderr.log').write_text(q.stderr)
 assert q.returncode==0,'Read-only health/prerequisite query failed; preserve logs'
 return json.loads(q.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:rows=list(pool.map(read,['90.90.93.81','90.90.93.84','90.90.93.188']))
text=json.dumps(dict(read_only=True,device_launch=False,test_reexecuted=False,hosts=rows),separators=(',',':'))
if len(text.encode())>4096:
 for r in rows:
  for q in r.get('health_queries',[]):q['raw']=q.get('raw',[])[:2]
 text=json.dumps(dict(read_only=True,device_launch=False,test_reexecuted=False,hosts=rows),separators=(',',':'))
assert len(text.encode())<=4096;print(text)
