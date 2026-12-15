"""Retry only capture after confirmed network-initialization failure and worker exit."""
import json,os,subprocess,sys,time
from pathlib import Path
ROOT=Path.cwd();STATE=ROOT/'countmetaphase-diagnostic02';STATE.mkdir(exist_ok=True)
REV='9c124044f70771a50bcc3ac1f5bc7464e34535dd'
evidence=json.loads((ROOT/'countmetaphase-network-first-error.json').read_text());assert evidence['own_workers_still_alive']==0
assert sum(len(h['workers']) for h in evidence['hosts'])==64
assert all(h['node_result']['exit_code']==1 for h in evidence['hosts'])
build=json.loads((ROOT/'countmetaphase-build/result.json').read_text());offline=json.loads((ROOT/'countmetaphase-offline-jit01/result.json').read_text())
assert build['status']==offline['status']=='PASS' and build['revision']==offline['revision']==REV
assert len(offline['variants'])==2 and all(x['status']=='PASS' for x in offline['variants'])
with (STATE/'started.json').open('x') as f:json.dump(dict(revision=REV,pid=os.getpid(),wall_time=time.time(),retry_scope='capture only; retained runtime and compiled diagnostics'),f)
exits={}
for name,timeout in [('countmetaphase_capture_r2',7000),('countmetaphase_analyze_r2',1800)]:
 (STATE/'stage.json').write_text(json.dumps(dict(revision=REV,pid=os.getpid(),stage=name,wall_time=time.time())))
 with (STATE/(name+'.stdout')).open('wb') as out,(STATE/(name+'.stderr')).open('wb') as err:p=subprocess.run([sys.executable,str(Path(__file__).with_name(name+'.py'))],cwd=ROOT,stdout=out,stderr=err,timeout=timeout)
 exits[name]=p.returncode;(STATE/'stage-exits.json').write_text(json.dumps(exits,indent=2))
 assert p.returncode==0,'Capture-only retry failed at '+name+'; inspect retained evidence before any further retry'
r=json.loads((ROOT/'countmetaphase-alignedtimer02/phase-statistics.json').read_text(encoding='utf-8'))
assert r['status']=='PASS' and r['revision']==REV and r['metadata_envelopes']==6144
report=dict(r,stage_exits=exits,acceptance_measurement=False)
(STATE/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(report,ensure_ascii=True))
