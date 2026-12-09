"""Read only the failed case's saved log and identify its first Python boundary."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
CODE=r'''
import json,re
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-wave-p1-auto-5137dd7-host79-bs256-v1')
case='pairfold-urma-w64'
state=json.loads((root/'benchmark-receipt.json').read_text())
assert state['phase']==case and state['runs'][case]['status']=='EXITED'
log=root/(case+'-benchmark.log')
with log.open('rb') as stream:raw=stream.read(2*1024*1024)
lines=raw.decode('utf-8',errors='replace').splitlines()
first=next((i for i,s in enumerate(lines) if 'error code is 507018' in s),None)
report=dict(read_only=True,device_launch=False,test_reexecuted=False,host='90.90.93.79',case=case,
            status=state['status'],active=state.get('active'),exit_code=state['runs'][case]['exit_code'],
            log_bytes=log.stat().st_size,log_lines_read=len(lines),log_truncated=log.stat().st_size>len(raw))
if first is not None:
 match=re.match(r'\[rank(\d+)\]',lines[first]);prefix=match.group(0) if match else ''
 starts=[i for i in range(first) if 'Traceback (most recent call last)' in lines[i] and (not prefix or lines[i].startswith(prefix))]
 start=starts[-1] if starts else max(0,first-100)
 report['first_python_frames']=[s[:260] for s in lines[start:first] if 'File "' in s and (not prefix or s.startswith(prefix))][-8:]
 report['first_python_error']=lines[first][:330]
 report['earlier_runtime_errors']=[s[:230] for s in lines[:first] if any(t in s.lower() for t in ['[error]','errorcode','aicore error','task exception','device error','error code'])][-3:]
 report['first_error_line']=first+1
pids=[]
for line in lines:
 match=re.search(r'\b(84069[0-9]|84070[0-9])\b',line)
 if match and match.group(1) not in pids:pids.append(match.group(1))
files=[]
for directory in ['/root/ascend/log/debug/plog','/root/ascend/log/plog']:
 folder=Path(directory)
 if folder.is_dir():
  for pid in pids[:4]:files += [str(p) for p in folder.glob('*'+pid+'*') if p.is_file()][:2]
report['matching_plogs']=files[:4]
# Full stdout remains green; this bounded selection contains no framework dumps.
text=json.dumps(report,separators=(',',':'));assert len(text.encode())<=4096
print(text)
'''
q=subprocess.run([*find_ssh('90.90.93.79'),'python3 -'],input=CODE,capture_output=True,text=True,timeout=120)
Path('p1-failure-read.stdout.log').write_text(q.stdout);Path('p1-failure-read.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Failed-case read did not complete; inspect saved diagnostic output'
assert len(q.stdout.encode())<=4096
print(q.stdout.strip())
