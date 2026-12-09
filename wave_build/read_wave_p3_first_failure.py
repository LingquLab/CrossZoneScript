"""Read first P3 failure boundary without replaying builds or device work."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import json,re
from pathlib import Path
build=Path('/root/deepep-build-validation/ep16-wave-p3-build-f70dcf5-host79-v1')
root=Path('/root/deepep-build-validation/ep16-wave-p3-first4-f70dcf5-host79-bs256-v1')
b=json.loads((build/'prepare-receipt.json').read_text())
s=json.loads((root/'benchmark-receipt.json').read_text())
a=s.get('active');r=s.get('runs',{}).get(s.get('phase'),{})
d=dict(read_only=True,device_launch=False,test_reexecuted=False,build_status=b['status'],revision=b['revision'],plan_abi=b['plan_abi'],build_checks=[{k:v.get(k) for k in ('phase','exit_code')} for v in b['checks']],benchmark=summarize(s,(Path('/proc')/str(a['pid'])).exists() if a else None),error_type=s.get('error_type'))
log=root/(str(s.get('phase'))+'-benchmark.log')
if log.is_file():
 with log.open('rb') as f:raw=f.read(2*1024*1024)
 lines=raw.decode('utf-8',errors='replace').splitlines()
 first=next((i for i,line in enumerate(lines) if any(t in line for t in ('RuntimeError:','AssertionError:','ValueError:','ImportError:','error:'))),None)
 d['log_bytes']=log.stat().st_size;d['truncated']=len(raw)<log.stat().st_size
 if first is not None:
  m=re.match(r'\[rank\d+\]',lines[first]);prefix=m.group(0) if m else ''
  d['first_error_line']=first+1;d['first_error']=lines[first][:400]
  d['python_frames']=[line[:230] for line in lines[max(0,first-90):first] if 'File "' in line and (not prefix or line.startswith(prefix))][-4:]
  d['error_context']=[line[:240] for line in lines[first+1:first+10] if (not prefix or line.startswith(prefix))][:5]
text=json.dumps(d,separators=(',',':'));assert len(text.encode())<=4096
print(text)
'''
q=subprocess.run([*find_ssh('90.90.93.79'),'python3 -'],input=(HERE/'compact_wave_receipt.py').read_text()+'\n'+CODE,capture_output=True,text=True,timeout=120)
Path('p3-first-failure.stdout.log').write_text(q.stdout);Path('p3-first-failure.stderr.log').write_text(q.stderr)
assert q.returncode==0,'P3 saved evidence read failed; do not replay test'
assert len(q.stdout.encode())<=4096
print(q.stdout.strip())
