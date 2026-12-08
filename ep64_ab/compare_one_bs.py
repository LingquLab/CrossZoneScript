import json,logging,shlex,time,os
from concurrent.futures import ThreadPoolExecutor
from run_pod94_99 import parse_9499_hosts,ssh_exec,ssh_connect_host,ctr_exec,check_all_idle,PYTHON_BIN
logging.disable(logging.CRITICAL)
ROOT='/mnt/share/megamoe_ep64_integrated_e261'
REVS={'base':'16cdc6b21273b80d7020d841c647481fedc4e4a0','candidate':'25cd25c5044393bae81dcf0d4c4457bfb4b12a88'}
BS=int(os.environ['COMPARE_BS']); assert BS in (32,64,128,256,512,1024)
u,entries=parse_9499_hosts();h,pw=entries[0]
run_dir=ROOT+f'/results/compare-bs{BS}-'+time.strftime('%Y%m%d-%H%M%S',time.gmtime())
reuse=os.environ.get('COMPARE_REUSE_BASE_DIR')
if reuse:
 assert BS==512 and reuse==ROOT+'/results/compare-bs512-20261208-110253'
 run_dir=reuse
snaps={}
for variant,rev in REVS.items():
 code='import pathlib; a=[p for p in pathlib.Path('+repr(ROOT+'/src/'+variant+'/.megamoe-runs/code')+').glob('+repr(rev+'-*')+') if p.is_dir()]; assert len(a)==1; print(a[0])'
 rc,out,_=ssh_exec(h,u,pw,['python3','-c',code],timeout=20); assert rc==0
 snaps[variant]=out.strip()
rc,_,_=ssh_exec(h,u,pw,['mkdir','-p',run_dir],timeout=20); assert rc==0
if reuse:
 code="import pathlib; p=pathlib.Path("+repr(run_dir)+"); assert len(list(p.glob('base-rank*.json')))==64 and not list(p.glob('candidate-rank*.json')); assert all((p/f'base-rank{r:04d}-seed{s}.pt').is_file() for r in range(64) for s in (0,1))"
 rc,_,_=ssh_exec(h,u,pw,['python3','-c',code],timeout=25);assert rc==0
worker=r'''
import hashlib,json,os,pathlib,sys
import torch,torch.distributed as dist,torch_npu
sys.path.insert(0,os.environ['SNAP']+'/tests')
import deep_gemm,test_mega_moe as test
from deep_gemm.mega.pod_union_policy import select_pod_union_flash_policy

def digest(t): return hashlib.sha256(t.contiguous().view(torch.uint8).cpu().numpy().tobytes()).hexdigest()
def worker(local_rank):
 rank,world,group=test.init_dist(local_rank,8); assert world==64
 out=pathlib.Path(os.environ['OUT']); variant=os.environ['VARIANT']; bs=int(os.environ['BS'])
 pol=select_pod_union_flash_policy(bs,ep=64,local_ranks=8,hidden=5120,intermediate_hidden=2304,experts=384,topk=6,shared=1,low_latency=True)
 assert pol.backend==('v5' if bs>=512 else ('v0' if variant=='candidate' or bs==256 else 'mte'))
 base=deep_gemm.SymmBuffer(group,384,bs,6,5120,2304,num_shared_experts=1,union_sync=pol.union_sync,union_port_ids=[r//8 for r in range(world)] if pol.union_sync else None)
 if pol.combine_urma: base.prepare_combine_urma([r//8 for r in range(world)])
 case=test.MegaMoECase(group,5120,2304,384,6,bs,1,activation_clamp=10.0,with_baseline=False,base=base,routing='balanced')
 case.combine_urma=pol.combine_urma
 weights=[digest(t) for pair in (case.transformed_l1_weights,case.transformed_l2_weights,case.transformed_shared_l1_weights,case.transformed_shared_l2_weights) for t in pair]
 case.create_inputs(bs)
 deep_gemm._C.set_dry_run(True)
 try:
  case.run_fused(low_latency=True)
 finally:
  deep_gemm._C.set_dry_run(False)
 dist.barrier(group)
 stats=torch.arange(6,device='npu',dtype=torch.int32)+17; expected_stats=stats.clone()
 refs={}; reports=[]
 for epoch in range(12):
  seed=epoch%2
  case.create_inputs(bs,seed_offset=seed)
  fingerprints=[digest(t) for t in (*case.x,case.topk_idx,case.topk_weights)]
  idx=case.topk_idx.cpu().flatten(); idx=idx[(idx>=0)&(idx<384)]
  counts=torch.bincount(idx,minlength=384).to(device='npu',dtype=torch.int32)
  dist.all_reduce(counts,group=group); expected_stats+=counts.reshape(world,-1)[rank]
  case.y.fill_(float('nan')); dist.barrier(group)
  y=case.run_fused(stats,low_latency=True); torch.npu.synchronize()
  assert torch.isfinite(y).all().item(), 'nonfinite output'
  assert torch.count_nonzero(y).item()>0, 'all-zero output'
  assert torch.equal(stats,expected_stats), 'routing counts mismatch'
  value=y.cpu().clone(); bits=value.view(torch.int16)
  if seed not in refs:
   refs[seed]=bits.clone()
   path=out/f'base-rank{rank:04d}-seed{seed}.pt'
   if variant=='base':
    torch.save({'output':value,'fingerprints':fingerprints,'weights':weights},path)
   else:
    ref=torch.load(path,map_location='cpu',weights_only=True)
    assert ref['fingerprints']==fingerprints and ref['weights']==weights, 'input/weight identity mismatch'
    a,b=value.float(),ref['output'].float()
    diff=float(test.calc_diff(a,b)); td=float(((a-b).square().sum(dim=1)/(a.square()+b.square()).sum(dim=1).clamp_min(1e-30)).max().item())
    reports.append({'seed':seed,'global_diff':diff,'max_token_diff':td,'max_abs_error':float((a-b).abs().max().item()),'bit_mismatches':int((bits!=ref['output'].view(torch.int16)).sum().item())})
    assert diff<5e-6 and td<5e-6, f'candidate/base numerical mismatch: rank={rank} seed={seed} global_diff={diff:.9g} max_token_diff={td:.9g}'
  else:
   assert torch.equal(bits,refs[seed]), 'repeat output mismatch'
 (out/f'{variant}-rank{rank:04d}.json').write_text(json.dumps({'rank':rank,'status':'PASS','epochs':12,'comparisons':reports,'finite':True,'routing_counts_checked':True,'repeats_bit_exact':True}))
 dist.barrier(group);case.destroy();base.destroy();dist.destroy_process_group()
if __name__=='__main__':torch.multiprocessing.spawn(worker,nprocs=8)
'''
with ssh_connect_host(h,u,pw) as client:
 with client.open_sftp() as sftp:
  with sftp.open(run_dir+'/compare_worker_default_resume.py','w') as f:f.write(worker)
all_nodes={}
for vi,variant in ([(1,'candidate')] if reuse else enumerate(('base','candidate'))):
 deadline=time.monotonic()+120; consecutive_idle=0
 while time.monotonic()<deadline:
  occ=check_all_idle(entries,u)
  consecutive_idle=consecutive_idle+1 if not any(occ.values()) else 0
  if consecutive_idle>=2: break
  time.sleep(5)
 assert consecutive_idle>=2, 'NPU busy or indeterminate; do not launch: '+str(occ)
 def launch(item):
  ni,(host,password)=item
  env={'MASTER_ADDR':'173.27.3.99','MASTER_PORT':str(28711+2*vi),'HCCL_IF_BASE_PORT':str(60532+1000*vi),'BS':str(BS),'HCCL_NPU_SOCKET_PORT_RANGE':'auto','WORLD_SIZE':'8','RANK':str(ni),'SNAP':snaps[variant],'VARIANT':variant,'OUT':run_dir,'PYTHONPATH':snaps[variant],'DG_JIT_CACHE_DIR':'/tmp/megamoe-ep64-jit-cache'}
  cmd='source '+shlex.quote(ROOT+'/worker_env.sh')+' && '+shlex.join(['env',*[k+'='+v for k,v in env.items()],'timeout','-k','20','900',PYTHON_BIN,run_dir+'/compare_worker_default_resume.py'])+' > '+shlex.quote(run_dir+f'/{variant}-default-resume-node{ni:02d}.log')+' 2>&1'
  rc,_,_=ctr_exec(host,u,password,cmd,timeout=950)
  return {'node':ni,'rc':rc}
 with ThreadPoolExecutor(max_workers=8) as pool: nodes=list(pool.map(launch,enumerate(entries)))
 all_nodes[variant]=nodes
 assert all(r['rc']==0 for r in nodes), variant+' failed; logs: '+run_dir
 time.sleep(5)
summary=r'''
import json,pathlib
p=pathlib.Path(RUN_DIR)
b=[json.loads(x.read_text()) for x in p.glob('base-rank*.json')]; c=[json.loads(x.read_text()) for x in p.glob('candidate-rank*.json')]
assert {r['rank'] for r in b}==set(range(64)) and {r['rank'] for r in c}==set(range(64))
metrics=[m for r in c for m in r['comparisons']]; assert len(metrics)==128
report={'status':'PASS','base_revision':BASE,'candidate_revision':CAND,'bs':BS,'ranks':64,'epochs_per_variant':12,'compared_seed_rank_pairs':len(metrics),'global_diff_max':max(m['global_diff'] for m in metrics),'max_token_diff':max(m['max_token_diff'] for m in metrics),'max_abs_error':max(m['max_abs_error'] for m in metrics),'bit_mismatches':sum(m['bit_mismatches'] for m in metrics),'threshold':5e-6,'routing_counts_checked':True,'repeat_consistency_checked':True,'performance_run':False,'independent_mathematical_reference':False,'run_dir':str(p)}
(p/'summary.json').write_text(json.dumps(report)); print(json.dumps(report))
'''
summary='RUN_DIR='+repr(run_dir)+'\nBASE='+repr(REVS['base'])+'\nBS='+repr(BS)+'\nCAND='+repr(REVS['candidate'])+'\n'+summary
rc,out,_=ctr_exec(h,u,pw,shlex.join([PYTHON_BIN,'-c',summary]),timeout=45)
assert rc==0,'incomplete results: '+run_dir
print(out.strip())
