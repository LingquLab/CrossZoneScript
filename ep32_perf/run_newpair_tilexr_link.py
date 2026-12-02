"""Guarded bidirectional TileXR RDMA correctness test on new pair."""
import pathlib,json,runpy,subprocess,concurrent.futures,uuid,time,shlex
HERE=pathlib.Path(__file__).resolve().parent
HOSTS=['90.90.93.188','90.90.93.79']

def main():
 shared=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829');m=runpy.run_path(str(shared/'productfa10-performance-driver.py'));co=runpy.run_path(str(HERE/'coordinator_finish_on_foreign.py'))
 pre=list(m['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 def remote(h,code,timeout=60):
  p=subprocess.run(pre+['root@'+h,'python3 -'],input=code,capture_output=True,text=True,timeout=timeout);assert p.returncode==0,p.stderr[-400:];return json.loads(p.stdout)
 tag=uuid.uuid4().hex[:12];root='/root/deepep-validation-6473-newpair-v1/tilexr-link-test-'+tag;archive=pathlib.Path('newpair-tilexr-link-'+tag);archive.mkdir();guard=(HERE/'guard_finish_on_foreign.py').read_text()
 sf=pathlib.Path('newpair-tilexr-link-status.json');state={'status':'PREPARING','root':root,'archive':str(archive.resolve())};sf.write_text(json.dumps(state))
 prepared={}
 for rank,h in enumerate(HOSTS):
  script='#!/bin/bash\nset -eo pipefail\nsource /root/deepep-validation-6473-newpair-v1/env.sh\n'
  build='/root/deepep-validation-6473-newpair-v1/tilexr-link-v1'
  exports={'LD_LIBRARY_PATH':build+'/install/lib:/root/deepep-validation-6473-newpair-v1/comm/lib:/usr/local/Ascend/cann-9.2.T101/lib64:/usr/local/Ascend/driver/lib64/driver','TILEXR_IPC_SCOPE':'local','TILEXR_ENABLE_RDMA':'1','TILEXR_ENABLE_UDMA':'0','TILEXR_ENABLE_SDMA':'0','TILEXR_RDMA_DEVICE':'hrn5_0','TILEXR_RDMA_PORT':'1','TILEXR_RDMA_GID_INDEX':'1','TILEXR_RDMA_MTU':'4096','TILEXR_RDMA_MODE':'aiv','TILEXR_RDMA_DMA_MODE':'indep_ub','TILEXR_RDMA_DB_MODE':'hard','TILEXR_COMM_ID':'90.90.93.188:19090','TILEXR_RDMA_TIMEOUT_MS':'20000'}
  for k,v in exports.items():script+='export '+k+'='+shlex.quote(v)+'\n'
  # Direction 2 makes both ranks transmit and validate in the same matched run.
  script+='exec '+shlex.join([build+'/bench-build/bench',str(rank),'0','512','512','2','0',build+'/bench-build/bench_kernel.o','--run','1'])+'\n'
  code="import pathlib,json; r=pathlib.Path("+repr(root)+");r.mkdir(exist_ok=False);(r/'guard.py').write_text("+repr(guard)+");(r/'launch.sh').write_text("+repr(script)+");print(json.dumps({'prepared':True}))"
  remote(h,code)
  prepared[h]=root+'/guard.py'
 probe="import subprocess,json,re;p=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=20);print(json.dumps({'healthy':p.returncode==0 and len(re.findall(r'Ascend950PR\\s*\\|\\s*OK',p.stdout))==16,'idle':p.stdout.count('No running processes found in NPU')==16}))"
 deadline=time.monotonic()+3600
 while True:
  with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:checks=list(pool.map(lambda h:remote(h,probe),HOSTS))
  assert all(x['healthy'] for x in checks),'Device health failure'
  if all(x['idle'] for x in checks):break
  state['status']='WAITING_IDLE';sf.write_text(json.dumps(state));assert time.monotonic()<deadline,'Idle wait expired';time.sleep(30)
 configs={h:dict(argv=['/bin/bash','--noprofile','--norc',root+'/launch.sh'],cwd=root,environment={},nonce=tag,agent_python='/usr/bin/python3',evidence_root=root+'/guard-active-once',launch_ledger=root+'/launch-once.json',launcher_timeout=180,run_interval=2,probe_budget=8,heartbeat_timeout=8,term_grace=3,finish_on_runtime_foreign=False) for h in HOSTS}
 state['status']='GUARDED_RUN';sf.write_text(json.dumps(state))
 with co['experiment_lock'](pathlib.Path('newpair-device-experiment.lock')):execution=co['run_attempt'](pre,HOSTS,prepared,configs,archive/'execution',timeout=300,stable_seconds=30)
 (archive/'execution-result.json').write_text(json.dumps(execution));rows=[]
 code="import pathlib,json;r=pathlib.Path(ROOT);g=[];samples=[]\nfor p in r.glob('guard-active-once/**/guard-result.json'):\n d=json.loads(p.read_text());g.append({k:d.get(k) for k in ['status','exit_code','cleanup_confirmed','runtime_contended','reason']})\nfor p in r.glob('guard-active-once/**/launcher.log'):\n for s in p.read_text(errors='replace').splitlines():\n  if s.startswith('MATCHED_SAMPLE '):samples.append(json.loads(s.split(' ',1)[1]))\nprint(json.dumps({'guards':g,'samples':samples}))"
 for h in HOSTS:rows.append({'host':h,'evidence':remote(h,'ROOT='+repr(root)+'\n'+code)})
 passed=all(x['evidence']['guards'] and all(g.get('exit_code')==0 and g.get('cleanup_confirmed') is True for g in x['evidence']['guards']) and x['evidence']['samples'] and all(s.get('correct') is True and s.get('completed')==512 for s in x['evidence']['samples']) for x in rows)
 result={'status':'PASS' if passed else 'FAIL','root':root,'execution_status':execution.get('status'),'reason':execution.get('reason'),'hosts':rows};(archive/'result.json').write_text(json.dumps(result));state.update(status='FINISHED',result=result);sf.write_text(json.dumps(state));print(json.dumps(result));assert passed,'TileXR link failed; inspect saved evidence before retry'
if __name__=='__main__':main()
