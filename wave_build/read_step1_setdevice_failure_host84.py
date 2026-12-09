"""Read terminal baseline SetDevice failure, matched plogs and current health."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
CODE=r'''
import concurrent.futures,json,re,subprocess
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-gate0-step1-host84-bs256-v2/measurements/baseline')
s=json.loads((root/'benchmark-receipt.json').read_text());assert s['status']=='FAIL' and not s.get('active')
log=root/'baseline-benchmark.log';assert log.stat().st_size<16*1024*1024
lines=log.read_text(errors='replace').splitlines()
r=dict(read_only=True,device_launch=False,test_reexecuted=False,host='90.90.93.84',status=s['status'],log_bytes=log.stat().st_size)
indices=[i for i,x in enumerate(lines) if any(k in x for k in ['RuntimeError:','507033','[ERROR]','ERR001','Inner Error','EI000'])]
if indices:
 i=indices[0];r['first_error_context']=[x[:240] for x in lines[max(0,i-2):min(len(lines),i+7)]]
r['python_frames']=[x[:230] for x in lines if 'File "' in x][:3]
text='\n'.join(lines);pids=list(dict.fromkeys(re.findall(r'PID[:= ]+(\d+)',text)+re.findall(r'pid\s*:\s*(\d+)',text)))[:2]
r['plogs']=[]
for pid in pids:
 for p in sorted(Path('/root/ascend/log').glob('**/plog-'+pid+'*.log'))[:2]:
  if p.stat().st_size>8*1024*1024:continue
  rows=p.read_text(errors='replace').splitlines();errors=[x[:300] for x in rows if '[ERROR]' in x][:3]
  r['plogs'].append(dict(file=p.name,bytes=p.stat().st_size,first_errors=errors))
def health(device):
 try:q=subprocess.run(['npu-smi','info','-t','health','-i',str(device)],capture_output=True,text=True,timeout=8)
 except (OSError,subprocess.TimeoutExpired):return dict(device=device,status='QUERY_FAILED')
 rows=[x.strip()[:140] for x in q.stdout.splitlines() if any(k in x for k in ['Health Status','Error Code','Error Information'])]
 return dict(device=device,exit_code=q.returncode,rows=rows)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:views=list(pool.map(health,range(16)))
(root/'current-health-read.json').write_text(json.dumps(views,indent=2))
r['health_ok_devices']=[v['device'] for v in views if any(re.search(r'Health Status\s*:\s*OK\b',x) for x in v.get('rows',[]))]
r['health_other']=[v for v in views if v['device'] not in r['health_ok_devices']][:4]
q=subprocess.run(['python3','-c',CHECKER,'-'],input=json.dumps({'version':1,'defaults':{'devices':list(range(16))},'environments':[{'name':'90.90.93.84','ssh':'local'}]}),capture_output=True,text=True,timeout=45)
assert q.returncode in (0,1,3);d=json.loads(q.stdout)['environments'][0];r['occupancy']=dict(status=d['status'],busy_or_unknown=[x['id'] for x in d['devices'] if x['state']!='idle'])
text=json.dumps(r,separators=(',',':'));assert len(text.encode())<=4096;print(text)
'''
q=subprocess.run([*ssh,'python3 -'],input='CHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+CODE,capture_output=True,text=True,timeout=180)
Path('host84-setdevice-failure.stdout.log').write_text(q.stdout);Path('host84-setdevice-failure.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Read-only SetDevice diagnosis stopped; inspect saved logs';assert len(q.stdout.encode())<=4096;print(q.stdout.strip())
