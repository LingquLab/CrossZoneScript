"""Await the live correctness launcher, then run the dependent aligned timer stage."""
import json,subprocess,sys,time
from pathlib import Path
ROOT=Path.cwd();STATE=ROOT/'countmeta-acceptance01';STATE.mkdir(exist_ok=True)
REV='a8e006d16d24fd66bb817d4b556d09bf5803e2e5'
receipt=ROOT/'countmeta-correctness-shallow01/execution-result.json'
assert not (STATE/'timer-started.json').exists(),'Prior timer execution exists; inspect before retry'
observations=[];deadline=time.monotonic()+2200;missing=0
while not receipt.exists():
 assert time.monotonic()<deadline,'Correctness observer deadline; inspect original task, do not restart it'
 ps="Get-CimInstance Win32_Process -Filter 'ProcessId=47176' | Select-Object ProcessId,CommandLine | ConvertTo-Json -Compress"
 p=subprocess.run(['powershell.exe','-NoProfile','-Command',ps],capture_output=True,text=True,timeout=45)
 assert p.returncode==0,'Correctness process observation failed; original task was not restarted'
 row=json.loads(p.stdout) if p.stdout.strip() else None
 live=bool(row and 'countmeta_correctness_run64.py' in row.get('CommandLine',''))
 observations.append(dict(wall_time=time.time(),pid=47176,live=live,execution_receipt=receipt.exists()))
 (STATE/'correctness-observations.json').write_text(json.dumps(observations,indent=2))
 if receipt.exists():break
 if not live:
  missing+=1
  assert missing<=5,'Original launcher absent without terminal receipt; inspect before any next launch'
  time.sleep(2)
 else:
  missing=0;time.sleep(30)
assert json.loads(receipt.read_text())['exit_code']==0,'Correctness task exited unsuccessfully; no timer work started'
previous=json.loads((ROOT/'countmeta-correctness01/result.json').read_text())
assert previous['status']=='PASS' and previous['revision']==REV
assert all(x['exit']==0 for x in previous['exits']) and len(previous['exits'])==8
ranks=sorted((r for h in previous['hosts'] for r in h['ranks']),key=lambda r:r['rank'])
assert [r['rank'] for r in ranks]==list(range(64))
assert all(r['correctness']=='PASS' and r['metadata'] and r['trace_validation']=='PASS' for r in ranks)
build=json.loads((ROOT/'countmeta-build/result.json').read_text())
assert build['revision']==REV and build['extension_sha256']=='fce4a9c27276167438ea5cdff11f16e4fe8a8c4699c5f82ec856006d919eab67'
(STATE/'correctness-gate.json').write_text(json.dumps(dict(status='PASS',revision=REV,ranks=64),indent=2))
def run(name,timeout):
 with (STATE/(name+'.stdout')).open('wb') as out,(STATE/(name+'.stderr')).open('wb') as err:
  p=subprocess.run([sys.executable,str(Path(__file__).with_name(name+'.py'))],cwd=ROOT,stdout=out,stderr=err,timeout=timeout)
 (STATE/(name+'.exit.json')).write_text(json.dumps(dict(exit_code=p.returncode)))
 return p.returncode
with (STATE/'timer-started.json').open('x') as f:json.dump(dict(revision=REV,wall_time=time.time()),f)
exit_code=run('countmeta_aligned_timer_run64',7000)
timer_result=ROOT/'countmeta-alignedtimer01/result.json'
if timer_result.exists():
 r=json.loads(timer_result.read_text());print(json.dumps(dict(stage='aligned_timer',result=r)))
assert exit_code==0,'Aligned timer stage failed; inspect saved evidence before retry'
exit_code=run('countmeta_timer_analyze_download',1800)
statistics=ROOT/'countmeta-alignedtimer01/aligned-timer-statistics.json'
if statistics.exists():
 r=json.loads(statistics.read_text())['report']
 compact={k:v for k,v in r.items() if k not in ('per_rank_metadata_us','per_rank_per_round_metadata_us')}
 print(json.dumps(dict(stage='metadata_acceptance',result=compact),ensure_ascii=False))
assert exit_code==0,'Metadata analysis or <20 us acceptance failed; inspect preserved statistics before optimization'
assert statistics.exists() and r['revision']==REV and r['metadata_goal_met']
(STATE/'result.json').write_text(json.dumps(dict(status='PASS',revision=REV,metadata_goal_met=True,aiv_metadata_us=r['aiv_metadata_us'],download=r['download']),ensure_ascii=False,indent=2))
