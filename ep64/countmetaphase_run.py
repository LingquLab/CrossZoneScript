"""Prepare and compile diagnostic branch, then collect three aligned phase captures."""
import json,os,subprocess,sys,time
from pathlib import Path
ROOT=Path.cwd();STATE=ROOT/'countmetaphase-diagnostic01';STATE.mkdir(exist_ok=True)
REV='9c124044f70771a50bcc3ac1f5bc7464e34535dd'
with (STATE/'started.json').open('x') as f:json.dump(dict(revision=REV,pid=os.getpid(),wall_time=time.time()),f)
exits={}
for name,timeout in [('countmetaphase_prepare',4000),('countmetaphase_offline_jit',1000),('countmetaphase_aligned_timer_run64',7000),('countmetaphase_analyze',1800)]:
 (STATE/'stage.json').write_text(json.dumps(dict(revision=REV,pid=os.getpid(),stage=name,wall_time=time.time())))
 with (STATE/(name+'.stdout')).open('wb') as out,(STATE/(name+'.stderr')).open('wb') as err:p=subprocess.run([sys.executable,str(Path(__file__).with_name(name+'.py'))],cwd=ROOT,stdout=out,stderr=err,timeout=timeout)
 exits[name]=p.returncode;(STATE/'stage-exits.json').write_text(json.dumps(exits,indent=2))
 assert p.returncode==0,'Diagnostic stage failed: '+name+'; inspect preserved evidence before retry'
r=json.loads((ROOT/'countmetaphase-alignedtimer01/phase-statistics.json').read_text(encoding='utf-8'))
assert r['status']=='PASS' and r['revision']==REV and r['metadata_envelopes']==6144
report=dict(r,stage_exits=exits,acceptance_measurement=False)
(STATE/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(report,ensure_ascii=True))
