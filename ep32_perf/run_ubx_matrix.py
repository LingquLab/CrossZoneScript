"""Serial guarded UBX matrix, rank-zero reports and per-host cleanup gates."""
import pathlib,json,runpy,concurrent.futures,uuid,time,sys
HERE=pathlib.Path(__file__).resolve().parent
HOSTS=['90.90.93.81','90.90.93.86']
def main():
 import run_roce433_pair as template
 import build_ubx_matrix as specs
 base=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/6473bca2-ed0c-42ed-84f2-fd3ded11f60b')
 state=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829');m=runpy.run_path(str(state/'productfa10-performance-driver.py'));co=runpy.run_path(str(HERE/'coordinator_finish_on_foreign.py'))
 rows=json.loads((base/'ubx-matrix-build-v1/results.json').read_text());assert len(rows)==16
 lookup={(x['label'],x['host']):x['result'] for x in rows}
 with (base/'ubx-matrix-run-once.json').open('x') as f:json.dump({'status':'CLAIMED'},f)
 sf=base/'ubx-matrix-run-status.json';overall={'status':'PREPARING','results':[],'current':None};sf.write_text(json.dumps(overall))
 guard=(HERE/'guard_finish_on_foreign.py').read_text();all_pass=True
 for label,rev in specs.SPECS:
  tag=uuid.uuid4().hex[:12];root='/root/deepep-test-validation/ubxmatrix-'+label+'-'+tag;archive=base/('ubxmatrix-run-'+label+'-'+tag);archive.mkdir()
  overall['current']={'label':label,'revision':rev,'root':root,'phase':'PREPARING'};sf.write_text(json.dumps(overall))
  prep=template.PREP.replace('433ecd2a25a34c82fd4f77668c4f722dace03cfe',rev).replace("['ROCE433_CPU_BUILD_PASS']","['MATRIX_CPU_BUILD_PASS','BASELINE807_CPU_BUILD_PASS','FRESH_CANN93_NATIVE_RUNTIME_CPU_PASS']").replace('roce433-',label+'-')
  def prepare(h):
   d=lookup[label,h];assert d['status'] in ['VERIFIED_REUSE','MATRIX_CPU_BUILD_PASS']
   values=dict(ROOT=root,BUILD=d['root'],WHEEL=d['wheel_sha256'],GUARD=guard,RANK=HOSTS.index(h),NONCE=tag)
   return h,m['remote'](h,''.join(k+'='+repr(v)+'\n' for k,v in values.items())+prep,150)
  try:
   with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:prepared=dict(pool.map(prepare,HOSTS))
  except Exception as e:
   overall['results'].append({'label':label,'revision':rev,'status':'PREPARATION_FAILED','error_type':type(e).__name__,'root':root});overall['status']='STOPPED_PREPARATION';sf.write_text(json.dumps(overall));raise
  configs={h:dict(argv=['/bin/bash','--noprofile','--norc',prepared[h]['launcher']],cwd=root,environment={},nonce=tag,agent_python='/usr/bin/python3',evidence_root=root+'/guard-active-once',launch_ledger=root+'/launch-once.json',launcher_timeout=900,run_interval=2,probe_budget=8,heartbeat_timeout=8,term_grace=3,finish_on_runtime_foreign=True) for h in HOSTS}
  probe="import subprocess,re,json; p=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=15); s=p.stdout; print(json.dumps({'ok':p.returncode==0,'healthy':len(re.findall(r'Ascend950PR\\s*\\|\\s*OK',s))==16,'idle':s.count('No running processes found in NPU')==16}))"
  deadline=time.monotonic()+3600;polls=0
  while True:
   polls+=1
   with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:checks=list(pool.map(lambda h:m['remote'](h,probe,40),HOSTS))
   assert all(x['ok'] and x['healthy'] for x in checks),'Device health/probe failure; stop matrix'
   overall['current'].update(phase='WAITING_IDLE',polls=polls);sf.write_text(json.dumps(overall))
   if all(x['idle'] for x in checks):break
   assert time.monotonic()<deadline,'Idle wait expired; do not launch'
   time.sleep(min(300,max(0,deadline-time.monotonic())))
  overall['current']['phase']='GUARDED_ADMISSION_AND_RUN';sf.write_text(json.dumps(overall))
  with co['experiment_lock'](state/'cann93-deepep-experiment.lock'):execution=co['run_attempt'](m['PRE'],HOSTS,{h:prepared[h]['guard'] for h in HOSTS},configs,archive/'execution',timeout=1000,stable_seconds=30)
  (archive/'execution-result.json').write_text(json.dumps(execution))
  posts=[]
  for h in HOSTS:posts.append({'host':h,'evidence':m['remote'](h,'ROOT='+repr(root)+'\n'+template.POST,90)})
  (archive/'post-results.json').write_text(json.dumps(posts))
  cleanup=all(x['evidence']['guards'] and all(g.get('cleanup_confirmed') is True for g in x['evidence']['guards']) for x in posts)
  launched_ok=all(x['evidence']['guards'] and all(g.get('exit_code')==0 for g in x['evidence']['guards']) for x in posts)
  reports=posts[0]['evidence'].get('results',[]);correct=bool(reports) and all(x.get('correctness')=='passed' and len(x.get('dispatch',{}).get('ranks',[]))==32 for x in reports)
  contended=any(g.get('runtime_contended') for x in posts for g in x['evidence']['guards']);passed=cleanup and launched_ok and correct
  result={'label':label,'revision':rev,'root':root,'archive':str(archive),'status':'PASS' if passed else 'FAIL','cleanup_confirmed':cleanup,'runtime_contended':contended,'execution_status':execution.get('status'),'reason':execution.get('reason'),'first_errors':[{'host':x['host'],'error':(x['evidence'].get('first_errors') or [''])[0][:250]} for x in posts]}
  if passed:
   v=reports[0]['dispatch'];result['performance']={k:v.get(k) for k in ['kernel_samples','mean_kernel_us','p50_kernel_us','p90_kernel_us','p99_kernel_us']};result['speedup_vs_roce433']=40.76375375/v['mean_kernel_us'] if not contended else None
  overall['results'].append(result);overall['current']=None;sf.write_text(json.dumps(overall));all_pass=all_pass and passed
  if not cleanup:overall['status']='STOPPED_CLEANUP_UNCONFIRMED';sf.write_text(json.dumps(overall));raise RuntimeError('Cleanup unconfirmed; next candidate not launched')
 overall['status']='COMPLETED';sf.write_text(json.dumps(overall));print(json.dumps({'status':'COMPLETED','all_pass':all_pass,'results':overall['results']}))
if __name__=='__main__':
 sys.path.insert(0,str(HERE));main()
