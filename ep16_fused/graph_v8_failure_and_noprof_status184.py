"""Read the first v8 failure boundary and current no-profiler progress."""
import subprocess
from transport import find_ssh
REMOTE=r'''
import collections,json,pathlib,re,subprocess,time
root=pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1')
result={'read_only':True,'checked_at':time.time(),'runs':[]}
for directory,suffix in [('fixed-graph-evidence-v8','graph-evidence-v8'),('fixed-graph-noprof-v1','graph-noprof-v1')]:
 d=root/directory;p=d/'receipt.json';entry={'run':directory,'receipt_exists':p.exists()}
 if not p.exists():result['runs'].append(entry);continue
 for attempt in range(3):
  try:receipt=json.loads(p.read_text());break
  except ValueError:
   if attempt==2:raise
   time.sleep(.1)
 entry.update({k:(str(receipt[k])[:500] if k=='error' and receipt.get(k) else receipt.get(k)) for k in ('status','stage','error','previous_v8_status')});entry['cases']=[]
 for row in receipt.get('cases',[]):
  brief={k:row.get(k) for k in ('variant','batch','status','exit_code','elapsed_seconds','clock_acceptance','profiling_enabled') if k in row}
  if row.get('status')=='RUNNING':
   brief['elapsed_now']=round(time.time()-row['started'],1)
   if row.get('pid'):
    q=subprocess.run(['ps','-p',str(row['pid']),'-o','stat=,etime='],capture_output=True,text=True,timeout=5);brief['process_state']=q.stdout.strip() or 'absent'
  case=d/(row['variant']+'-bs'+str(row['batch'])+'-m512-'+suffix)
  phases=collections.Counter();failures=[]
  for log in sorted(case.glob('output/*/case_00000/normal/progress_rank_*.jsonl')):
   for line in reversed(log.read_text(errors='replace').splitlines()):
    try:last=json.loads(line);break
    except ValueError:continue
   else:continue
   phases[last.get('phase','unknown')]+=1
   if last.get('phase')=='failed' and len(failures)<2:failures.append({k:(str(last.get(k))[:500] if k=='error' else last.get(k)) for k in ('rank','failed_phase','error')})
  brief['rank_phases']=dict(phases);brief['failure_examples']=failures
  if row.get('status')=='FAIL':
   stderr=case/'stderr.log'
   if stderr.exists():
    with stderr.open(errors='replace') as f:text=f.read(2000000)
    lines=text.splitlines();hits=[]
    for i,line in enumerate(lines):
     if re.search(r'RuntimeError:|AssertionError:|ValueError:|fault kernel_name=|Process \d+ terminated|Error:|Error code|error code is',line):
      hits.append({'line':i+1,'text':line[:600]})
      if len(hits)==8:break
    brief['first_error_lines']=hits
    idx=next((i for i,l in enumerate(lines) if re.search(r'-- Process \d+ terminated',l)),None)
    if idx is not None:brief['primary_trace']='\n'.join(lines[idx:idx+32])[:3800]
  entry['cases'].append(brief)
 result['runs'].append(entry)
output=json.dumps(result,separators=(',',':'))
assert len(output.encode())<30000, 'Compact report exceeds its 30KB budget'
print(output)
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=REMOTE,capture_output=True,text=True,timeout=90)
if p.returncode:raise RuntimeError(p.stderr[-400:])
print(p.stdout.strip())
