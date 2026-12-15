"""Run the authorized timer-off performance stage after complete metadata acceptance."""
import json,os,subprocess,sys,time
from pathlib import Path
ROOT=Path.cwd();STATE=ROOT/'countmeta2-formal01';STATE.mkdir(exist_ok=True)
REV='1c75d3dd434510aba0485ddefbd0690669162f96'
with (STATE/'started.json').open('x') as f:json.dump(dict(revision=REV,pid=os.getpid(),wall_time=time.time()),f)
receipt=ROOT/'countmeta2-validation-shallow01/execution-result.json'
observations=[];deadline=time.monotonic()+20500;missing=0
while not receipt.exists():
 assert time.monotonic()<deadline,'Validation observation deadline; inspect the original task before any new workload'
 started=json.loads((ROOT/'countmeta2-validation01/started.json').read_text());assert started['revision']==REV
 pid=started['pid'];ps="Get-CimInstance Win32_Process -Filter 'ProcessId="+str(pid)+"' | Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress"
 p=subprocess.run(['powershell.exe','-NoProfile','-Command',ps],capture_output=True,text=True,timeout=45)
 assert p.returncode==0,'Validation process observation failed; no performance task was launched'
 row=json.loads(p.stdout) if p.stdout.strip() else None;live=bool(row and 'countmeta2_validate.py' in row.get('CommandLine',''))
 observations.append(dict(wall_time=time.time(),pid=pid,live=live,receipt=receipt.exists()))
 (STATE/'validation-observations.json').write_text(json.dumps(observations,indent=2))
 if receipt.exists():break
 if not live:
  missing+=1;assert missing<=5,'Validation process absent without terminal receipt; inspect before proceeding';time.sleep(2)
 else:missing=0;time.sleep(30)
assert json.loads(receipt.read_text())['exit_code']==0,'Validation or <20 us acceptance failed; no performance task launched'
accepted=json.loads((ROOT/'countmeta2-validation01/result.json').read_text(encoding='utf-8'))
assert accepted['status']=='PASS' and accepted['revision']==REV and accepted['metadata_goal_met']
assert accepted['metadata_samples']==6144 and accepted['aiv_metadata_us']['mean']<20
assert accepted['correctness_ranks']==64 and accepted['trace_ranks']==64 and accepted['traces']==192
exits={}
def run(name,timeout):
 (STATE/'stage.json').write_text(json.dumps(dict(revision=REV,pid=os.getpid(),stage=name,wall_time=time.time())))
 with (STATE/(name+'.stdout')).open('wb') as out,(STATE/(name+'.stderr')).open('wb') as err:
  p=subprocess.run([sys.executable,str(Path(__file__).with_name(name+'.py'))],cwd=ROOT,stdout=out,stderr=err,timeout=timeout)
 exits[name]=p.returncode;(STATE/'stage-exits.json').write_text(json.dumps(exits,indent=2));return p.returncode
assert run('countmeta2_perf_run64',7000)==0,'Formal capture failed; inspect saved evidence before retry'
assert run('countmeta2_perf_analyze64',1800)==0,'Formal profiler analysis or evidence download failed; no workload retry performed'
f=ROOT/'countmeta2-perf01/statistics.json';r=json.loads(f.read_text(encoding='utf-8'))
assert r['status']=='PASS' and r['revision']==REV and r['ranks']==64
assert r['submitted_per_rank']==30 and r['retained_per_rank']==25
assert r['metadata']['timer_in_performance'] is False and r['metadata']['timer_diagnostic_samples']==0
assert r['metadata_acceptance']['goal_met'] and r['metadata_acceptance']['sample_count']==6144
assert r['raw_profiler_download']['all_sha256_verified']
report={k:v for k,v in r.items() if k!='health_at_launch'}
report['health_at_launch']=[dict(alias=x['alias'],query_successes=sum(d.get('exit')==0 for d in x['devices']),health_lines=sorted({line for d in x['devices'] for line in d.get('health_lines',[])})) for x in r['health_at_launch']]
(STATE/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(report,ensure_ascii=False))
