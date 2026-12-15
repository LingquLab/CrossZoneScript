"""Sequential candidate preparation, correctness, aligned traces and metadata acceptance."""
import json,os,subprocess,sys,time
from pathlib import Path
ROOT=Path.cwd();STATE=ROOT/'countmeta2-validation01';STATE.mkdir(exist_ok=True)
REV='1c75d3dd434510aba0485ddefbd0690669162f96'
with (STATE/'started.json').open('x') as f:json.dump(dict(revision=REV,pid=os.getpid(),wall_time=time.time()),f)
exits={}
def run(name,timeout):
 (STATE/'stage.json').write_text(json.dumps(dict(revision=REV,pid=os.getpid(),stage=name,wall_time=time.time())))
 with (STATE/(name+'.stdout')).open('wb') as out,(STATE/(name+'.stderr')).open('wb') as err:
  p=subprocess.run([sys.executable,str(Path(__file__).with_name(name+'.py'))],cwd=ROOT,stdout=out,stderr=err,timeout=timeout)
 exits[name]=p.returncode;(STATE/'stage-exits.json').write_text(json.dumps(exits,indent=2))
 return p.returncode
assert run('countmeta2_prepare',4000)==0,'Preparation failed; inspect retained build evidence before retry'
build=json.loads((ROOT/'countmeta2-build/result.json').read_text());assert build['status']=='PASS' and build['revision']==REV
assert run('countmeta2_correctness_run64',7000)==0,'Correctness failed; no aligned timer work started'
c=json.loads((ROOT/'countmeta2-correctness01/result.json').read_text());assert c['status']=='PASS' and c['revision']==REV
ranks=[r for h in c['hosts'] for r in h['ranks']];assert sorted(r['rank'] for r in ranks)==list(range(64))
assert all(r['correctness']=='PASS' and r['metadata'] and r['trace_validation']=='PASS' for r in ranks)
assert run('countmeta2_aligned_timer_run64',7000)==0,'Aligned timer capture failed; inspect saved stage evidence'
a=json.loads((ROOT/'countmeta2-alignedtimer01/result.json').read_text());assert a['status']=='PASS' and a['revision']==REV
exit_code=run('countmeta2_timer_analyze_download',1800)
f=ROOT/'countmeta2-alignedtimer01/aligned-timer-statistics.json'
if f.exists():
 r=json.loads(f.read_text(encoding='utf-8'))['report']
 report=dict(status='PASS' if r['metadata_goal_met'] else 'FAIL',revision=REV,stage_exits=exits,correctness_ranks=64,cases_per_rank=8,repeats_per_case=2,trace_ranks=64,traces=192,metadata_samples=r['aiv_metadata_us']['count'],aiv_metadata_us=r['aiv_metadata_us'],metadata_goal_us=20,metadata_goal_met=r['metadata_goal_met'],kernel_span_us=r['kernel_span_us'],per_round=r['per_round'],download=r['download'],extension_sha256=build['extension_sha256'])
 (STATE/'result.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(report,ensure_ascii=False))
assert exit_code==0,'Metadata analysis or <20 us acceptance failed; retain results for the next optimization'
assert f.exists() and report['metadata_samples']==6144 and report['metadata_goal_met']
