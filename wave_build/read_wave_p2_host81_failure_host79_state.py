"""Read bounded P2 failure evidence and other host state without rerunning either."""
import concurrent.futures,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import json,re
from pathlib import Path
suffix=HOST.rsplit('.',1)[1]
build=Path('/root/deepep-build-validation/ep16-wave-p2-build-e95287b-host'+suffix+'-v1')
root=Path('/root/deepep-build-validation/ep16-wave-p2-first4-e95287b-host'+suffix+'-bs256-v1')
p=build/'prepare-receipt.json';b=json.loads(p.read_text()) if p.is_file() else {}
p=root/'benchmark-receipt.json';s=json.loads(p.read_text()) if p.is_file() else {}
a=s.get('active')
d=dict(host=HOST,build_status=b.get('status'),revision=b.get('revision'),plan_abi=b.get('plan_abi'),build_checks=[{'phase':r['phase'],'exit_code':r['exit_code']} for r in b.get('checks',[])],benchmark_status=s.get('status'),phase=s.get('phase'),completed=len(s.get('results',{})),error_type=s.get('error_type'),active={k:a.get(k) for k in ('version','pid')} if a else None)
if a:d['process_exists']=(Path('/proc')/str(a['pid'])).exists()
phase=s.get('phase');r=s.get('runs',{}).get(phase,{})
d['run']={k:r.get(k) for k in ('status','exit_code')}
d['first_errors']=[x[:300] for x in r.get('first_errors',[])[:4]]
if HOST=='90.90.93.81' and phase:
 log=root/(phase+'-benchmark.log')
 if log.is_file():
  with log.open('rb') as f:raw=f.read(2*1024*1024)
  lines=raw.decode('utf-8',errors='replace').splitlines()
  first=next((i for i,line in enumerate(lines) if any(t in line for t in ('RuntimeError:','AssertionError:','ValueError:','ImportError:','error:'))),None)
  d['log_bytes']=log.stat().st_size;d['log_truncated']=len(raw)<log.stat().st_size
  if first is not None:
   d['first_error_line']=first+1;d['first_log_error']=lines[first][:380]
   d['python_frames']=[line[:220] for line in lines[max(0,first-70):first] if 'File "' in line][-4:]
print(json.dumps(d,separators=(',',':')))
'''
def read(host):
 q=subprocess.run([*find_ssh(host),'python3 -'],input='HOST='+repr(host)+'\n'+CODE,capture_output=True,text=True,timeout=120)
 suffix=host.rsplit('.',1)[1]
 Path('p2-state-'+suffix+'.stdout.log').write_text(q.stdout);Path('p2-state-'+suffix+'.stderr.log').write_text(q.stderr)
 assert q.returncode==0,'P2 saved state read failed; do not replay test'
 return json.loads(q.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(read,['90.90.93.81','90.90.93.79']))
report=dict(read_only=True,device_launch=False,test_reexecuted=False,hosts=rows)
text=json.dumps(report,separators=(',',':'));assert len(text.encode())<=4096
print(text)
