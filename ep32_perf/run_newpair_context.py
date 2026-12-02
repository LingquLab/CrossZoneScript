"""Serial clock-aligned context experiments on new pair; clean samples only."""
import pathlib,sys,json,runpy,subprocess,concurrent.futures,uuid,time
HERE=pathlib.Path(__file__).resolve().parent
HOSTS=['90.90.93.188','90.90.93.79']
REV='be6ce6c41ef1bff5d8388cd0b6bbd5fae4ae6e11'
def main():
 sys.path.insert(0,str(HERE))
 import run_roce433_pair as template
 from test_o3_o4_fixes import PATCH
 from pidfd_compat import patch_guard
 shared=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829')
 m=runpy.run_path(str(shared/'productfa10-performance-driver.py'))
 pre=list(m['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 def remote(h,code,timeout=120):
  p=subprocess.run(pre+['root@'+h,'/root/ep8flow/bin/python -'],input=code,capture_output=True,text=True,timeout=timeout)
  assert p.returncode==0,p.stderr[-900:]
  return json.loads(p.stdout)
 builds={x['host']:x['result'] for x in json.loads(pathlib.Path('newpair-o5-build-results.json').read_text())}
 assert set(builds)==set(HOSTS)
 co=runpy.run_path(str(HERE/'coordinator_finish_on_foreign.py'))
 tag=uuid.uuid4().hex[:12];sf=pathlib.Path('newpair-context-'+tag+'-status.json');state={'status':'PREPARING','seed':20261128,'clock_align':True,'results':[]};sf.write_text(json.dumps(state));print(json.dumps({'status_file':str(sf)}),flush=True)
 guard=patch_guard((HERE/'guard_finish_on_foreign.py').read_text())
 for variant in ['v0','v1','v2','v3']:
  headers={'dispatch':(HERE/'p5p6_headers'/((variant if variant in ['v1','v3'] else 'v0')+'_dispatch.hpp')).read_text(),'rdma':(HERE/'p5p6_headers'/('v2_rdma.hpp' if variant=='v2' else 'v0_rdma.hpp')).read_text(),'encoder':(HERE/'fusion_headers/rdma_batch_encode.hpp').read_text()}
  patch=PATCH;a=patch.index("p=pkg/'include/deep_ep/comm/rdma_batch_encode.hpp'");b=patch.index("p=pkg/'include/deep_ep/comm/rdma_wire.hpp'")
  patch=patch[:a]+"(pkg/'include/deep_ep/impls/ep/ubx_dispatch.hpp').write_text(HEADERS['dispatch'])\n(pkg/'include/deep_ep/comm/rdma.hpp').write_text(HEADERS['rdma'])\n(pkg/'include/deep_ep/comm/rdma_batch_encode.hpp').write_text(HEADERS['encoder'])\nchanges.append(VARIANT)\n"+patch[b:]
  prep=template.PREP.replace('433ecd2a25a34c82fd4f77668c4f722dace03cfe',REV).replace("['ROCE433_CPU_BUILD_PASS']","['NEWPAIR_O5_CPU_BUILD_PASS']").replace('90.90.93.81','90.90.93.188').replace('source /usr/local/Ascend/cann-9.3.0/set_env.sh','source /root/deepep-validation-6473-newpair-v1/env.sh').replace("'--backend','rdma'","'--clock-align','--clock-align-mode','stream','--backend','rdma'")+patch
  accepted=False
  for attempt in range(1,21):
   nonce=uuid.uuid4().hex[:12];root='/root/deepep-validation-6473-newpair-v1/context-'+variant+'-'+nonce;archive=pathlib.Path('newpair-context-'+variant+'-'+nonce);archive.mkdir()
   state.update(current={'variant':variant,'attempt':attempt,'root':root,'archive':str(archive.resolve())});sf.write_text(json.dumps(state))
   def prepare(h):
    d=builds[h];assert d['status']=='NEWPAIR_O5_CPU_BUILD_PASS'
    values=dict(ROOT=root,BUILD=d['root'],WHEEL=d['wheel_sha256'],GUARD=guard,RANK=HOSTS.index(h),NONCE=nonce,HEADERS=headers,VARIANT=variant)
    return h,remote(h,''.join(k+'='+repr(v)+'\n' for k,v in values.items())+prep,240)
   with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:prepared=dict(pool.map(prepare,HOSTS))
   configs={h:dict(argv=['/bin/bash','--noprofile','--norc',prepared[h]['launcher']],cwd=root,environment={},nonce=nonce,agent_python='/root/ep8flow/bin/python',evidence_root=root+'/guard-active-once',launch_ledger=root+'/launch-once.json',launcher_timeout=900,run_interval=2,probe_budget=8,heartbeat_timeout=8,term_grace=3,finish_on_runtime_foreign=False) for h in HOSTS}
   with co['experiment_lock'](pathlib.Path('newpair-device-experiment.lock')):execution=co['run_attempt'](pre,HOSTS,{h:prepared[h]['guard'] for h in HOSTS},configs,archive/'execution',timeout=1000,stable_seconds=30)
   (archive/'execution-result.json').write_text(json.dumps(execution))
   posts=[{'host':h,'evidence':remote(h,'ROOT='+repr(root)+'\n'+template.POST,90)} for h in HOSTS];(archive/'post-results.json').write_text(json.dumps(posts))
   if execution.get('status')=='NOT_LAUNCHED_WAIT':
    assert all(not x['evidence'].get('results') for x in posts)
    print(json.dumps({'variant':variant,'attempt':attempt,'status':'WAITING_IDLE','reason':execution.get('reason')}),flush=True);time.sleep(30);continue
   guards=[g for x in posts for g in x['evidence']['guards']];reports=posts[0]['evidence'].get('results',[])
   clean=len(guards)==2 and all(g.get('cleanup_confirmed') is True and g.get('exit_code')==0 and not g.get('runtime_contended') for g in guards)
   correct=bool(reports) and all(x.get('correctness')=='passed' and len(x.get('dispatch',{}).get('ranks',[]))==32 for x in reports)
   result={'variant':variant,'status':'PASS' if clean and correct else 'FAIL','root':root,'archive':str(archive.resolve()),'execution':execution.get('status'),'reason':execution.get('reason'),'guards':guards,'first_errors':[x['evidence']['first_errors'] for x in posts]}
   if clean and correct:result['performance']={k:reports[0]['dispatch'].get(k) for k in ['kernel_samples','mean_kernel_us','p50_kernel_us','p90_kernel_us','p99_kernel_us']}
   state['results'].append(result);sf.write_text(json.dumps(state));print(json.dumps(result),flush=True)
   assert clean and correct,'Stop on actual launch failure or contention; inspect evidence'
   accepted=True;break
  assert accepted,'No clean admission within attempt budget'
 state.update(status='COMPLETED',current=None);sf.write_text(json.dumps(state));print(json.dumps(state))
if __name__=='__main__':main()
