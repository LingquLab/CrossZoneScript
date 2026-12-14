"""Resume a user-paused BS1024 run, preserving validated checkpoints and using fresh labels."""
import argparse,hashlib,json,math,re,sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'mega_env'))
from pod_probe import run_jump
RUN='bs1024-timeline-e5b6781b-20261214-1'
EXPECTED={'main_before':'d488218ad678a81497a6422849d03894a1886b1c','parent':'f53d8bb78fed6342c6140e6429ed0a716cc37f33','pull4':'cb8f76b5e5bcb9dd8de8a424822c9acbc7a3a2a6','startup':'0fd0efd747076001daa28d2f18e06c4a1af2224c','main_after':'d488218ad678a81497a6422849d03894a1886b1c'}
CHECKPOINT=r'''
import concurrent.futures,json,os,pathlib,subprocess
controllers=[]
for p in pathlib.Path('/proc').glob('[0-9]*'):
 try:
  if ('MEGAMOE_CONTROLLER_RUN_ID='+RUN).encode() in (p/'environ').read_bytes().split(b'\0'):controllers.append(int(p.name))
 except OSError:pass
CPU="""
import hashlib,json,pathlib
root=pathlib.Path('/dev/shm/bs1024-timeline-e5b6781b-node'+str(NODE));owned=0
for p in pathlib.Path('/proc').glob('[0-9]*'):
 try:
  env=(p/'environ').read_bytes().split(b'\\0')
  if ('MEGAMOE_TEST_RUN_ID='+RUN).encode() in env and ('MEGAMOE_TEST_ROOT='+str(root)).encode() in env:owned+=1
 except OSError:pass
prepared=json.loads((root/'prepared.json').read_text())
assert hashlib.sha256((root/'worker_bs1024_timeline.py').read_bytes()).hexdigest()==prepared['worker_sha256']=='1e9d12eab8c3291149bca211f593b587c724e5abddb5997cd7d909900e9157cc','WORKER_CHANGED'
packages=json.loads((root/'source-manifest.json').read_text())
for package in packages:
 source=root/(package['label']+'-'+package['revision'][:7])/'src'
 assert (source.parent/'revision.txt').read_text().strip()==package['revision'],'REVISION_CHANGED'
 libs=list((source/'deep_gemm').glob('_C*.so'));assert len(libs)==1 and hashlib.sha256(libs[0].read_bytes()).hexdigest()==package['binary_sha256'],'BINARY_CHANGED'
 for name,want in package['source_hashes'].items():
  p=source/name
  if want is None:assert not p.exists(),'UNEXPECTED_SOURCE'
  else:assert hashlib.sha256(p.read_bytes()).hexdigest()==want,'SOURCE_CHANGED'
print(json.dumps({'node':NODE,'owned_remaining':owned,'artifacts_verified':True}))
"""
def one(node):
 code='NODE='+str(node)+'\nRUN='+repr(RUN)+'\n'+CPU
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=8','root@7.248.102.'+str(57+node),'docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -'],input=code,text=True,capture_output=True,timeout=30)
 if p.returncode==0:return json.loads(p.stdout)
 return {'node':node,'owned_remaining':None,'artifacts_verified':False}
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(one,range(8)))
p=pathlib.Path('/tmp/bs1024-timeline-e5b6781b-run')/(RUN+'-batch1.json')
checkpoint=json.loads(p.read_text()) if p.is_file() else None
if checkpoint is not None:assert checkpoint['run_id']==RUN,'CHECKPOINT_RUN_MISMATCH'
print(json.dumps({'controllers_remaining':len(controllers),'nodes':nodes,'checkpoint':checkpoint,'read_only':True}))
'''

def accept(document,rows,workers,provenance):
 if not document:return
 assert document.get('run_id')==RUN,'CHECKPOINT_RUN_MISMATCH'
 for original in document.get('results',[]):
  row=dict(original);label=row['label'];variant=row.get('variant')
  if variant is None:
   matches=[name for name in EXPECTED if re.fullmatch(re.escape(name)+r'(?:_resume1)?_attempt\d+',label)]
   assert len(matches)==1,'UNRECOGNIZED_CHECKPOINT_LABEL';variant=matches[0]
  assert variant in EXPECTED and row['revision']==EXPECTED[variant],'CHECKPOINT_REVISION_MISMATCH'
  assert row['bs']==1024 and row['capacity']==1024 and row['ranks']==64 and row['samples']==30
  assert row['correctness'] and row['bitwise_reference'] and row['timer_output_bitwise_equal'] and len(row['captures'])==3
  assert math.isfinite(row['timer0_p50_us']) and 0<row['timer0_p50_us']<=row['timer0_p95_us']
  assert all(c['bs']==1024 and c['capacity']==1024 and c['ranks']==64 and c['correctness'] and c['timer_output_bitwise_equal'] for c in row['captures'])
  states=[w for w in document.get('workers',[]) if w['label']==label]
  assert len(states)==1 and len(states[0]['nodes'])==8 and all(n.get('rc')==0 and n.get('owned_remaining')==0 for n in states[0]['nodes']),'CHECKPOINT_GROUP_NOT_CLEAN'
  if any(r['variant']==variant for r in rows):continue
  row['variant']=variant;row['preserved_checkpoint']=provenance;rows.append(row);workers.extend(states)

def transform(source):
 replacements={
  "audit=root/'bs1024-timeline-audit'":"audit=root/'bs1024-timeline-resume1-audit'",
  'results=[];workers=[];history=[];deadline=time.monotonic()+3600':'results=list(RESUMED_RESULTS);workers=list(RESUMED_WORKERS);history=list(RESUME_HISTORY);deadline=time.monotonic()+3600',
  "name+'_attempt'+str(attempt)":"name+'_resume1_attempt'+str(attempt)",
  'if not pending:break':"if not pending:\n   print(save({'run_id':RUN,'batch':1,'state':'BATCH_COMPLETE','started_npu':False,'workers':[]}));return",
 }
 for before,after in replacements.items():
  assert source.count(before)==1,'RESUME_SOURCE_ANCHOR_CHANGED';source=source.replace(before,after)
 compile(source,'resumed-bs1024-driver','exec');return source

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
 args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
 assert args['run_id']==RUN and args['batch']==1 and args['driver_iteration']==2
 root=Path.cwd();pause=root/'bs1024-timeline-paused.json';stopped=json.loads(pause.read_text())
 assert stopped['paused'] and not stopped['resume_authorized'] and stopped['driver_termination_confirmed'] and stopped['jump_controllers_remaining']==0
 assert len(stopped['nodes'])==8 and all(n['owned_remaining']==0 and n['own_npu_pids']==0 and n['npu_queries_ok'] for n in stopped['nodes'])
 execution=json.loads((root/'runs/bs1024-timeline-run/1/execution/execution.json').read_text());assert execution['status']=='CANCELLED'
 saved=root/'bs1024-resume1-checkpoint.json';assert not saved.exists(),'RESUME_ALREADY_ATTEMPTED_INSPECT_STATE'
 with tempfile.TemporaryFile() as f:
  f.write(('RUN='+repr(RUN)+'\n'+CHECKPOINT).encode());f.seek(0)
  remote=json.loads(run_jump(args,'python3 -',input_file=f,timeout=50))
 assert remote['controllers_remaining']==0 and len(remote['nodes'])==8 and all(n.get('owned_remaining')==0 and n.get('artifacts_verified') for n in remote['nodes']),'LIVE_RESUME_PRECHECK_FAILED'
 rows=[];workers=[]
 local=root/'bs1024-timeline-full.json'
 if local.is_file():accept(json.loads(local.read_text()),rows,workers,'green-saved-report')
 accept(remote['checkpoint'],rows,workers,'jump-saved-checkpoint')
 saved.write_text(json.dumps({'run_id':RUN,'read_only_precheck':remote,'preserved_results':rows,'preserved_workers':workers}))
 pause.write_text(json.dumps({'run_id':RUN,'paused':False,'resume_authorized':True,'state':'RESUMING','driver_iteration':2,'data_preserved':True,'preserved_variants':[r['variant'] for r in rows]}))
 base=Path(__file__).with_name('run.py')
 scope={'__name__':'bs1024_resumed_driver','__file__':str(base),'RESUMED_RESULTS':rows,'RESUMED_WORKERS':workers,'RESUME_HISTORY':[{'resume_generation':1,'preserved_variants':[r['variant'] for r in rows],'pause_interrupted':True}]}
 exec(compile(transform(base.read_text()),str(base),'exec'),scope)
 original=scope['compact']
 def compact(report):
  output=original(report);output.update(resume_generation=1,driver_iteration=2,preserved_variants=[r['variant'] for r in rows]);return output
 scope['compact']=compact;scope['main']()
if __name__=='__main__':main()
