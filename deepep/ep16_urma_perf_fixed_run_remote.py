"""Run the RM-loader-fixed candidate after idle checks; preserve each case and CQ audit."""
import argparse,contextlib,hashlib,json,os,pathlib,re,socket,sys,time,traceback
run_deadline=time.monotonic()+1500
base=pathlib.Path(sys.argv[1]);prefix=base.parents[1]
prepare=json.loads((base/'prepare-result.json').read_text())
assert prepare['revision']=='3cb085acf1900dc5459151a1b80f72ec0df99d55'
assert not (base/'run-receipt.json').exists(),'attempt already exists; inspect saved effects instead of replay'
for artifact in prepare['artifacts']:
 p=pathlib.Path(artifact['path']);assert hashlib.sha256(p.read_bytes()).hexdigest()==artifact['sha256']
for key in list(os.environ):
 if key.startswith(('TILEXR_','UBX_')) or key in ('ASCEND_VISIBLE_DEVICES','ASCEND_RT_VISIBLE_DEVICES'):
  os.environ.pop(key,None)
os.environ['TILEXR_UDMA_ROOTINFO_PATH']='/etc/new_hccl_rootinfo.json'
os.environ['TILEXR_LOG_LEVEL']='info'
os.environ['LD_LIBRARY_PATH']=':'.join([prepare['build'],prepare['runtime_install']+'/lib',
 '/usr/local/Ascend/driver/lib64/driver',os.environ.get('LD_LIBRARY_PATH','')])
root=pathlib.Path(os.environ['TILEXR_UDMA_ROOTINFO_PATH']);raw=root.read_bytes()
assert hashlib.sha256(raw).hexdigest()=='096ec11a0e37b64e0270fffc0ca0f5a24a06fdb9ee3a9b44ca32d37ffb73f3d5'
results=base/'results';assert not results.exists(), 'results already exist; inspect before replay'
# Reuse the versioned local inventory and read-only checker already deployed for this host.
probe=prefix/'urma-connect-c8cda59a7ffa'
import subprocess
occupancies=[];current={'stage':'preflight'}
def occupancy(wait=120):
 assert run_deadline-time.monotonic()>wait+300, 'bounded run window exhausted before next workload'
 r=subprocess.run(['/usr/bin/python3',str(probe/'ops/npu_status.py'),str(probe/'env_list.json'),'--wait-timeout',str(wait),'--interval','5'],
  capture_output=True,text=True,timeout=wait+40)
 report=json.loads(r.stdout);occupancies.append({'stage':dict(current),'exit_code':r.returncode,**report})
 (base/'occupancies.json').write_text(json.dumps(occupancies))
 assert r.returncode==0 and report.get('safe_to_use'), 'server busy/unknown; workload not started'
occupancy()
port=19500
used_ports={port+i*40+j for i in range(18) for j in (0,20)}|{port+720,port+721}
for value in sorted(used_ports):
 with socket.socket() as connection:connection.bind(('127.0.0.1',value))
receipt={'revision':prepare['revision'],'host':'90.90.93.86','base':str(base),'rootinfo_sha256':hashlib.sha256(raw).hexdigest(),
 'warmup':10,'measured':50,'bs':[1,4,8,16,32,64,128,256,512],
 'groups':{'within_4p':[0,1,2,3],'same_zone_across_4p':[0,4,8,12]},
 'shared_qps_per_rank':36,'forwarders_per_rank':36,'round_ipc_barriers':True,'port':port,
 'prepare':prepare,'state':'started'}
(base/'run-receipt.json').write_text(json.dumps(receipt))
sys.path.insert(0,str(pathlib.Path(prepare['source'])/'tests/hardware'))
import run_ep16_first_hop as benchmark
original_case=benchmark.run_case;original_calibrate=benchmark.calibrate_local
latest_models={};refresh_counts={}
import time

def calibrate(build,install,devices,nics,port,directory):
 current.update(stage='clock_calibration',devices=list(devices),bs=None);occupancy()
 result=original_calibrate(build,install,devices,nics,port,directory)
 latest_models[tuple(devices)]=directory
 return result

def run_case(args,output,path,devices,tokens,port,clock_models):
 current.update(stage='benchmark',path=path,devices=list(devices),bs=tokens);occupancy()
 clock_models=latest_models[tuple(devices)]
 if any(not 0<=time.time()*1000-int((clock_models/f'local{rank}.model').read_text().split()[-1])<180000 for rank in range(4)):
  refresh_counts[path]=refresh_counts.get(path,0)+1
  clock_models=clock_models.parent/f'clock-calibration-refresh{refresh_counts[path]}'
  current.update(stage='clock_refresh')
  original_calibrate(args.build,args.clock_install,devices,['']*4,args.port+720+(path!='within_4p'),clock_models)
  latest_models[tuple(devices)]=clock_models
  current.update(stage='benchmark',path=path,bs=tokens);occupancy()
 result=original_case(args,output,path,devices,tokens,port,clock_models)
 audit=[]
 for rank in range(4):
  queue_path=output/f'rank{rank}.timings.jsonl.queues.jsonl'
  rows=[json.loads(line) for line in queue_path.read_text().splitlines()]
  assert len(rows)==36 and len({v['sq'] for v in rows})==36 and len({v['cq'] for v in rows})==36
  assert all(v['sq_head']==v['sq_tail'] and v['consumed_cqe']==v['submitted_so'] for v in rows)
  assert sum(v['sq_head'] for v in rows)==60*3*tokens
  assert sum(v['consumed_cqe'] for v in rows)==60*3*min(tokens,12)
  log=(output/f'rank{rank}.log').read_text(errors='replace')
  routes=re.findall(r'EP16 shared route rank=(\d+) qp=(\d+) peer=(\d+) remoteQp=(\d+) localEid=(\d+) remoteEid=(\d+) sq=(\d+) cq=(\d+)',log)
  assert len(routes)==36, 'missing physical QP routing evidence'
  eid_count=len({v[4] for v in routes});assert eid_count==(3 if path=='within_4p' else 1)
  audit.append({'rank':rank,'physical_qps':36,'selected_eids':eid_count,
   'sq_bbs':sum(v['sq_head'] for v in rows),'so_cqes':sum(v['consumed_cqe'] for v in rows)})
 (output/'queue-audit-summary.json').write_text(json.dumps(audit))
 current.update(stage='post_case_idle');occupancy(wait=5)
 return result
benchmark.calibrate_local=calibrate;benchmark.run_case=run_case
args=argparse.Namespace(build=pathlib.Path(prepare['build']),output=results,port=port,exchange=True,
 forwarders=36,urma=True,clock_install=pathlib.Path(prepare['clock_install']),path=None,
 warmup=10,measured=50,tick_hz=1000000000)
try:
 with (base/'benchmark.stdout').open('w') as out,(base/'benchmark.stderr').open('w') as err:
  with contextlib.redirect_stdout(out),contextlib.redirect_stderr(err):benchmark.run(args)
 summary=json.loads((results/'summary.json').read_text());compact=[]
 for path,cases in summary.items():
  assert len(cases)==9
  for bs,result in cases.items():
   assert result['passed'] and result['backend']=='urma'
   compact.append({'path':path,'bs':int(bs),'mean_us':result['slowest_rank']['mean_us'],
    'p95_us':result['slowest_rank']['p95_us'],'aggregate_GBps':result['aggregate_effective_GBps'],
    'rank_mean_us':result['rank_mean_us'],'per_rank_mean_us':{r:v['mean_us'] for r,v in result['per_rank'].items()},
    'bytes_per_rank':result['bytes_per_rank'],'active_qps_per_rank':result['active_qps_per_rank']})
 current.update(stage='completed',bs=None);occupancy()
 receipt.update(state='passed',cases=len(compact));(base/'run-result.json').write_text(json.dumps(receipt))
 print(json.dumps({'passed':True,'revision':prepare['revision'],'host':'90.90.93.86','results':str(results),
  'cases':compact,'occupancy_checks':len(occupancies),'final_occupancy':occupancies[-1]['summary']}),flush=True)
except BaseException as error:
 receipt.update(state='failed',failed_stage=dict(current),error=str(error));(base/'run-result.json').write_text(json.dumps(receipt))
 print(json.dumps({'passed':False,'revision':prepare['revision'],'stage':current,'error':str(error),'results':str(results)}),flush=True)
 for p in sorted(results.glob('**/*.log')):
  text=p.read_text(errors='replace')
  if p.parent.name=='clock-calibration' or p.parent.name=='tokens'+str(current.get('bs')):
   print(json.dumps({'log':str(p),'tail':text[-1800:]}),flush=True)
 traceback.print_exc(file=open(base/'exception.log','w'))
 raise SystemExit(1)
