"""Guarded same-revision EP32 baseline on host81/host86."""
import pathlib,json,runpy,concurrent.futures,uuid,sys
HERE=pathlib.Path(__file__).resolve().parent
PREP=r'''
import pathlib,json,hashlib,subprocess,shlex
r=pathlib.Path(ROOT);r.mkdir(parents=True,exist_ok=False)
b=pathlib.Path(BUILD);d=json.loads((b/'build-result.json').read_text());assert d['revision']=='807f9349393606511390db7a35f004517ab34116' and d['wheel_sha256']==WHEEL
assert d['status'] in ['BASELINE807_CPU_BUILD_PASS','FRESH_CANN93_NATIVE_RUNTIME_CPU_PASS']
w=list((b/'wheels').glob('*.whl'));assert len(w)==1 and hashlib.sha256(w[0].read_bytes()).hexdigest()==WHEEL
launcher=b/'source/tests/elastic/test_ep_low_latency.py';assert hashlib.sha256(launcher.read_bytes()).hexdigest()=='9e526dc5e2ae84e46520bfb45ba880e83ba8359cde8a86c54273beaa7143e482'
assert pathlib.Path('/var/run/ascend-topologyd/virtualTopology.xml').is_file()
for x in ['jit-cache','logs/ascend','logs/shmem']: (r/x).mkdir(parents=True)
(r/'guard.py').write_text(GUARD)
args=[d['python'],str(launcher),'--backend','rdma','--group-backend','tcpstore','--num-nodes','2','--num-processes','16','--node-rank',str(RANK),'--master-addr','90.90.93.81','--master-port','19090','--shmem-ip-port','tcp://90.90.93.81:19091','--num-tokens','32','--num-max-tokens-per-rank','32','--hidden','3584','--num-topk','8','--num-experts','384','--dtype','fp8','--fp8-scale-dtype','int32','--route','normal','--seed','20261128','--do-cpu-sync','0','--correctness-repeats','1','--dispatch-only','--warmup','10','--num-iters','100','--perf-tail','50','--output',str(r/'perf-result.json'),'--output-dir',str(r/'results'),'--run-name','baseline807-'+NONCE]
package=pathlib.Path(d['python']).parent.parent/'lib/python3.11/site-packages/deep_ep'
script='#!/bin/bash\nset -eo pipefail\nunset LD_PRELOAD PYTHONPATH RANK WORLD_SIZE LOCAL_RANK LOCAL_WORLD_SIZE TORCHELASTIC_RUN_ID\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nulimit -Sn 65536\n'
exports={'SHMEM_ROOT':d['SHMEM_ROOT'],'EP_JIT_CACHE_DIR':str(r/'jit-cache'),'DEEPEP_UBX_RDMA_GID_INDEX':'1','DEEPEP_LL_BACKEND':'rdma','MASTER_ADDR':'90.90.93.81','ASCEND_RT_VISIBLE_DEVICES':','.join(map(str,range(16))),'ASCEND_PROCESS_LOG_PATH':str(r/'logs/ascend'),'SHMEM_LOG_PATH':str(r/'logs/shmem'),'SHMEM_LOG_TO_STDOUT':'1','PYTHONDONTWRITEBYTECODE':'1'}
for k,v in exports.items():script+='export '+k+'='+shlex.quote(v)+'\n'
script+='export LD_LIBRARY_PATH='+shlex.quote(str(package/'.libs'))+':"${LD_LIBRARY_PATH:-}"\nexec '+shlex.join(args)+'\n'
(r/'launch.sh').write_text(script);subprocess.run(['bash','-n',str(r/'launch.sh')],check=True)
print(json.dumps({'root':str(r),'guard':str(r/'guard.py'),'python':'/usr/bin/python3','launcher':str(r/'launch.sh')}))
'''
POST=r'''
import pathlib,json
r=pathlib.Path(ROOT);p=r/'perf-result.json';o={'report_exists':p.is_file(),'guards':[]}
for f in r.glob('guard-active-once/**/guard-result.json'):
 d=json.loads(f.read_text());o['guards'].append({k:d.get(k) for k in ['status','exit_code','cleanup_confirmed','runtime_contended','reason','samples_acceptable']})
if p.is_file():
 d=json.loads(p.read_text());(r/'report-preserved.json').write_text(json.dumps(d));o['results']=d.get('results',[])
logs=list(r.glob('guard-active-once/**/launcher.log'));o['first_errors']=[]
for p in logs:
 lines=p.read_text(errors='replace').splitlines();o['first_errors'] += [x[:600] for x in lines if any(k in x for k in ['Traceback','RuntimeError','AssertionError','failed_phase'])][:3]
print(json.dumps(o))
'''
def main():
 state=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829');m=runpy.run_path(str(state/'productfa10-performance-driver.py'))
 co=runpy.run_path(str(HERE/'coordinator_finish_on_foreign.py'));hosts=['90.90.93.81','90.90.93.86'];tag=uuid.uuid4().hex[:12];root='/root/deepep-test-validation/baseline807-pair81-86-'+tag
 archive=pathlib.Path('baseline807-pair81-86-'+tag);archive.mkdir();guard=(HERE/'guard_finish_on_foreign.py').read_text()
 builds={hosts[0]:'/root/deepep-build-validation/baseline807-host81-6473-v1',hosts[1]:'/root/deepep-build-validation/cann93-native-opt-three-b60180fa95c0/807'}
 wheels={hosts[0]:'13c3883275f3d3de83b8028093f916efb1e3876fc6d006371304ec1dceba8eca',hosts[1]:'2272ae2fefaa6727a8c654f7389ae4feead9c65b9c570e2003bd9f6025a45b87'}
 status={'root':root,'archive':str(archive.resolve()),'status':'PREPARING','revision':'807f9349393606511390db7a35f004517ab34116'};sf=pathlib.Path('baseline807-pair81-86-status.json');sf.write_text(json.dumps(status))
 def prep(h):
  values={'ROOT':root,'BUILD':builds[h],'WHEEL':wheels[h],'GUARD':guard,'RANK':hosts.index(h),'NONCE':tag}
  return h,m['remote'](h,''.join(k+'='+repr(v)+'\n' for k,v in values.items())+PREP,120)
 with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:prepared=dict(pool.map(prep,hosts))
 configs={h:{'argv':['/bin/bash','--noprofile','--norc',prepared[h]['launcher']],'cwd':root,'environment':{},'nonce':tag,'agent_python':'/usr/bin/python3','evidence_root':root+'/guard-active-once','launch_ledger':root+'/launch-once.json','launcher_timeout':900,'run_interval':2,'probe_budget':8,'heartbeat_timeout':8,'term_grace':3,'finish_on_runtime_foreign':True} for h in hosts}
 status['status']='GUARDED_ADMISSION_AND_RUN';sf.write_text(json.dumps(status))
 with co['experiment_lock'](state/'cann93-deepep-experiment.lock'):execution=co['run_attempt'](m['PRE'],hosts,{h:prepared[h]['guard'] for h in hosts},configs,archive/'execution',timeout=1000,stable_seconds=30)
 status.update(status='FINISHED',execution=execution);sf.write_text(json.dumps(status))
 posts=[]
 for h in hosts:posts.append({'host':h,'evidence':m['remote'](h,'ROOT='+repr(root)+'\n'+POST,60)})
 (archive/'post-results.json').write_text(json.dumps(posts));status['post_results']=str((archive/'post-results.json').resolve());sf.write_text(json.dumps(status))
 # Keep transport summary small. Full reports stay green-local.
 brief=[];passed=True
 for row in posts:
  d=row['evidence'];results=d.get('results',[]);passed=passed and bool(results) and all(x.get('correctness')=='PASS' for x in results) and bool(d['guards']) and all(x.get('exit_code')==0 and x.get('cleanup_confirmed') is True for x in d['guards'])
  brief.append({'host':row['host'],'report_exists':d['report_exists'],'guards':d['guards'],'case_count':len(results),'correctness_values':[x.get('correctness') for x in results],'first_errors':d['first_errors']})
 print(json.dumps({'root':root,'archive':str(archive.resolve()),'execution_status':execution.get('status'),'hosts':brief,'baseline_pass':passed,'optimization_started':False}))
 if not passed:raise SystemExit(1)
if __name__=='__main__':main()
