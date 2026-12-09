"""Distinguish a stale own worker from external occupancy and inspect saved results."""
import subprocess
from transport import find_ssh
REMOTE=r'''
import collections,json,pathlib,re
root=pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1/fixed-exact512-v1')
r=json.loads((root/'receipt.json').read_text());case=root/'baseline-bs512-m512-exact512-v1'
out={'read_only':True,'receipt_case':{k:r['cases'][0].get(k) for k in ('pid','started','elapsed_seconds','exit_code','external_interference')},'summary_exists':False,'phases':{},'pid_evidence':[]}
summary=case/'output/baseline-bs512-m512-exact512-v1/summary.json'
if summary.exists():
 s=json.loads(summary.read_text());out['summary_exists']=True;out['summary']={k:s.get(k) for k in ('status','world_size','case_count','result_count')}
 out['results']=[{'correctness':x.get('correctness'),'acceptance':x.get('clock_alignment',{}).get('acceptance')} for x in s.get('results',[])]
phases=collections.Counter()
for p in sorted(case.glob('output/*/case_00000/normal/progress_rank_*.jsonl')):
 lines=p.read_text(errors='replace').splitlines()
 if lines:
  try:row=json.loads(lines[-1]);phases[row.get('phase')]+=1
  except ValueError:pass
out['phases']=dict(phases)
out['replay_evidence_files']=len(list(case.glob('output/*/case_00000/normal/clock_graph/dispatch/rank_*/replay_00.json')))
for name in ('stdout.log','stderr.log'):
 p=case/name
 with p.open('rb') as f:
  f.seek(max(0,p.stat().st_size-160000));text=f.read().decode(errors='replace')
 lines=text.splitlines();out[name]={'bytes':p.stat().st_size,'relevant_lines':[x[:500] for x in lines if '317741' in x or 'Terminating process' in x or 'ProcessRaisedException' in x or 'RuntimeError:' in x][:20]}
for p in list(pathlib.Path('/root/ascend/log/debug/plog').glob('plog-317741_*'))[:2]:
 with p.open('rb') as f:
  f.seek(max(0,p.stat().st_size-500000));text=f.read().decode(errors='replace')
 lines=text.splitlines()
 out['pid_evidence'].append({'file':p.name,'errors':[x[:350] for x in lines if '[ERROR]' in x][:3],'task_matches':[x[:350] for x in lines if re.search(r'dispatch_jit|clock_wait_table|deepep|DeviceReset|Finalize',x)][:6]})
print(json.dumps(out,separators=(',',':')))
'''
p=subprocess.run([*find_ssh('90.90.93.184'),'python3 -'],input=REMOTE,capture_output=True,text=True,timeout=90)
if p.returncode:raise RuntimeError(p.stderr[-400:])
print(p.stdout.strip())
