import json,logging,shlex,time
from concurrent.futures import ThreadPoolExecutor
from run_pod94_99 import parse_9499_hosts,ssh_exec,ssh_connect_host,ctr_exec,check_all_idle,PYTHON_BIN
logging.disable(logging.CRITICAL)
REV='25cd25c5044393bae81dcf0d4c4457bfb4b12a88'
ROOT='/mnt/share/megamoe_ep64_integrated_e261'
u,entries=parse_9499_hosts(); h,pw=entries[0]
query='import pathlib; p=pathlib.Path('+repr(ROOT+'/src/candidate/.megamoe-runs/code')+'); a=[x for x in p.glob('+repr(REV+'-*')+') if x.is_dir()]; assert len(a)==1; print(a[0])'
rc,out,err=ctr_exec(h,u,pw,shlex.join([PYTHON_BIN,'-c',query]),timeout=25)
assert rc==0
snap=out.strip()
# Verify reference dependencies before any NPU initialization or launch.
probe='import importlib.util,pathlib; assert all(importlib.util.find_spec(m) is not None for m in ("torch","torch_npu","deep_ep","tilelang")); assert pathlib.Path('+repr(snap+'/third-party/tilelang_ops/swiglu_apply_weight_to_fp8.py')+').is_file()'
def preflight(item):
 host,password=item
 rc,_,_=ctr_exec(host,u,password,'source /usr/local/Ascend/cann-9.3.0/set_env.sh && '+shlex.join([PYTHON_BIN,'-c',probe]),timeout=30)
 return host,rc
with ThreadPoolExecutor(max_workers=8) as pool: checks=list(pool.map(preflight,entries))
assert all(rc==0 for _,rc in checks), 'reference dependencies unavailable: '+str(checks)
occ=check_all_idle(entries,u)
assert not any(occ.values()), 'NPU busy or indeterminate: '+str(occ)
run_dir=ROOT+'/results/precision-bs256-'+time.strftime('%Y%m%d-%H%M%S',time.gmtime())
rc,_,_=ssh_exec(h,u,pw,['mkdir','-p',run_dir],timeout=20); assert rc==0
worker=r'''
import json,os,pathlib,sys
import torch,torch.distributed as dist,torch_npu
sys.path.insert(0,os.environ['SNAP']+'/tests')
import deep_gemm,test_mega_moe as test
from deep_gemm.mega.pod_union_policy import select_pod_union_flash_policy

def worker(local_rank):
 rank,world,group=test.init_dist(local_rank,8)
 assert world==64
 policy=select_pod_union_flash_policy(256,ep=world,local_ranks=8,hidden=5120,intermediate_hidden=2304,experts=384,topk=6,shared=1,low_latency=True)
 assert policy.combine_urma and policy.union_sync is None
 base=deep_gemm.SymmBuffer(group,384,256,6,5120,2304,num_shared_experts=1)
 base.prepare_combine_urma([r//8 for r in range(world)])
 case=test.MegaMoECase(group,5120,2304,384,6,256,1,activation_clamp=10.0,with_baseline=True,base=base,routing='balanced')
 case.combine_urma=True
 original=test.check_output; metrics=[]
 def check(output,combined,rms_weight=None,rms_eps=None):
  assert rms_weight is None
  assert torch.isfinite(output).all().item() and torch.isfinite(combined).all().item()
  original(output,combined,rms_weight,rms_eps)
  a,b=output.float(),combined.float()
  metrics.append({'global_diff':float(test.calc_diff(a,b)), 'max_token_diff':float(((a-b).square().sum(dim=1)/(a.square()+b.square()).sum(dim=1).clamp_min(1e-30)).max().item())})
 test.check_output=check
 test.check_correctness(case,10,low_latency=True)
 assert len(metrics)>=2 and torch.isfinite(case.y).all().item()
 assert torch.count_nonzero(case.y).item()>0
 pathlib.Path(os.environ['OUT'],f'rank{rank:04d}.json').write_text(json.dumps({'rank':rank,'status':'PASS','reference_checks':len(metrics),'max_global_diff':max(m['global_diff'] for m in metrics),'max_token_diff':max(m['max_token_diff'] for m in metrics),'iterations':12}))
 dist.barrier(group); case.destroy(); base.destroy(); dist.destroy_process_group()
if __name__=='__main__': torch.multiprocessing.spawn(worker,nprocs=8)
'''
with ssh_connect_host(h,u,pw) as client:
 with client.open_sftp() as sftp:
  with sftp.open(run_dir+'/precision_worker.py','w') as f: f.write(worker)
def launch(item):
 ni,(host,password)=item
 exports={'MASTER_ADDR':'173.27.3.99','MASTER_PORT':'28671','HCCL_IF_BASE_PORT':'64532','WORLD_SIZE':str(len(entries)),'RANK':str(ni),'SNAP':snap,'OUT':run_dir,'PYTHONPATH':snap,'DG_JIT_CACHE_DIR':'/tmp/megamoe-ep64-jit-cache'}
 cmd='source '+shlex.quote(ROOT+'/worker_env.sh')+' && '+shlex.join(['env',*[k+'='+v for k,v in exports.items()],'timeout','-k','20','900',PYTHON_BIN,run_dir+'/precision_worker.py'])+' > '+shlex.quote(run_dir+f'/node{ni:02d}.log')+' 2>&1'
 rc,_,_=ctr_exec(host,u,password,cmd,timeout=950)
 return {'node':ni,'rc':rc}
with ThreadPoolExecutor(max_workers=8) as pool: nodes=list(pool.map(launch,enumerate(entries)))
summary_code='import pathlib,json; p=pathlib.Path('+repr(run_dir)+'); rows=[json.loads(x.read_text()) for x in p.glob("rank*.json")]; print(json.dumps({"rank_count":len(rows),"max_global_diff":max((r["max_global_diff"] for r in rows),default=None),"max_token_diff":max((r["max_token_diff"] for r in rows),default=None),"reference_checks":sum(r["reference_checks"] for r in rows)}))'
rc,out,_=ssh_exec(h,u,pw,['python3','-c',summary_code],timeout=25)
summary=json.loads(out) if rc==0 else {}
report={'revision':REV,'bs':256,'routing':'balanced','run_dir':run_dir,'nodes':nodes,'precision':summary,'threshold':5e-6,'performance_run':False}
with ssh_connect_host(h,u,pw) as client:
 with client.open_sftp() as sftp:
  with sftp.open(run_dir+'/summary.json','w') as f: f.write(json.dumps(report))
print(json.dumps(report))
assert all(n['rc']==0 for n in nodes) and summary.get('rank_count')==64 and summary.get('reference_checks',0)>=128, 'precision failed; saved logs retained'
