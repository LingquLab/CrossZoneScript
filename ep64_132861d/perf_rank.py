"""One rank: prepare outside capture, then exact AllReduce/sync/20exp/30 calls."""
import os
# Required when mixing eager torch operators and immediate native ACL submission.
os.environ['TASK_QUEUE_ENABLE']='0'
import argparse,ctypes,csv,hashlib,json,math,statistics,time
from pathlib import Path
from datetime import timedelta
p=argparse.ArgumentParser()
p.add_argument('--root',required=True);p.add_argument('--output',required=True)
p.add_argument('--node-rank',type=int,required=True);p.add_argument('--local-rank',type=int,required=True)
p.add_argument('--master',required=True);p.add_argument('--torch-port',type=int,required=True)
p.add_argument('--tilexr-port',type=int,required=True);p.add_argument('--domain',type=int,required=True)
p.add_argument('--tokens',type=int,required=True)
a=p.parse_args()
assert 1<=a.tilexr_port+a.domain<=65535 and a.tilexr_port+a.domain+1010<=65535,'communication domain/port exceeds native Full5Options contract'
root=Path(a.root);out=Path(a.output)/f'rank{a.node_rank*8+a.local_rank:04d}'
out.mkdir(parents=True,exist_ok=False)
rank=a.node_rank*8+a.local_rank;world=64
os.environ['MASTER_ADDR']=a.master;os.environ['MASTER_PORT']=str(a.torch_port)
os.environ['HCCL_CONNECT_TIMEOUT']='180';os.environ['HCCL_EXEC_TIMEOUT']='180'
os.environ['HCCL_WHITELIST_DISABLE']='1';os.environ['HCCL_NPU_SOCKET_PORT_RANGE']='auto'
local_runtime=Path(os.environ['FULL5_LOCAL_RUNTIME'])
local_runtime.mkdir(parents=True,exist_ok=True)
os.environ['ASCEND_WORK_PATH']=str(local_runtime/'runtime')
os.environ['ASCEND_CACHE_PATH']=str(local_runtime/'cache')
import importlib.metadata
import torch,torch_npu
import torch.distributed as dist
torch.npu.set_device(a.local_rank)
dist.init_process_group('hccl',rank=rank,world_size=world,timeout=timedelta(seconds=240))
# Process-group creation is lazy. Let HCCL initialize communication first.
# The collective and the synchronization below are outside profiler capture.
def stage(name):
    print(json.dumps(dict(phase=name,rank=rank,utc=time.time())),flush=True)
stage('HCCL_WARMUP')
reduction=torch.ones(128,device='npu',dtype=torch.float32)
dist.all_reduce(reduction)
torch.npu.synchronize()
assert reduction[0].item()==world,'setup collective failed'
os.environ['TILEXR_UDMA_ATTACH_EXISTING_RA']='1'
stage('HCCL_READY')
stream=torch.npu.current_stream()
lib=ctypes.CDLL(str(root/'build/continuous_bridge.so'))
lib.full5_prepare.argtypes=[ctypes.c_int,ctypes.POINTER(ctypes.c_char_p),ctypes.c_void_p];lib.full5_prepare.restype=ctypes.c_void_p
lib.full5_submit30.argtypes=[ctypes.c_void_p];lib.full5_submit30.restype=ctypes.c_int
lib.full5_validate.argtypes=[ctypes.c_void_p];lib.full5_validate.restype=ctypes.c_int
lib.full5_close.argtypes=[ctypes.c_void_p];lib.full5_close.restype=ctypes.c_int
binary=root/'build/full5_distributed.o'
args=['continuous-full5','--binary',str(binary),'--nnodes','8','--node-rank',str(a.node_rank),'--local-ranks','8','--local-rank',str(a.local_rank),'--master-addr',a.master,'--master-port',str(a.tilexr_port),'--domain',str(a.domain),'--tokens',str(a.tokens),'--local-experts','6','--topk','6','--shared','1','--ng','32','--nw','16','--nd','16','--ns','16','--nc','16','--clock-align','0','--cold-l2','0','--profile','0','--verify','1','--warmup','5','--iterations','30','--timeout','180']
argv=(ctypes.c_char_p*len(args))(*(v.encode() for v in args))
print(json.dumps({'phase':'PREPARING','rank':rank,'tokens':a.tokens,'utc':time.time()}),flush=True)
ctx=lib.full5_prepare(len(args),argv,ctypes.c_void_p(stream.npu_stream));assert ctx,'native preparation/functional verification failed'
padding=torch.ones((20000,30000),device='npu',dtype=torch.bfloat16)
padding_out=torch.empty_like(padding)
stage('FUNCTIONAL_VERIFIED')
# Resolve the exact exp path before capture, restoring the reduction input.
reduction.fill_(1)
torch.exp(padding,out=padding_out)
torch.npu.synchronize()
meta={'rank':rank,'world':world,'local_rank':a.local_rank,'node_rank':a.node_rank,'tokens_per_rank':a.tokens,'H':5120,'I':2304,'routed_experts':384,'local_experts':6,'topk':6,'shared_experts':1,'routing':'balanced','output_dtype':'bfloat16','rms_enabled':False,'activation_clamp':7.0,'input_encoding':'FP8 E4M3; packed UE8M0 scale pairs','expanded_weight_encoding':'FP8 E4M3','resources':{'G_AIC':32,'W_AIV':16,'D_AIV':16,'S_AIV':16,'C_AIV':16},'source_revision':'132861d9c2a93efb76dec0a8b4d0aafbdc50b3ff','torch':torch.__version__,'torch_npu':importlib.metadata.version('torch_npu'),'hccl_collective_before_tilexr':True,'tilexr_attach_existing_ra_requested':True,'profiler_level':'Level1','header_source_revision':'132861d9c2a93efb76dec0a8b4d0aafbdc50b3ff','kernel_sha256':hashlib.sha256(binary.read_bytes()).hexdigest(),'host_adapter_sha256':hashlib.sha256((root/'build/continuous_bridge.so').read_bytes()).hexdigest(),'submitted_calls':30,'discarded_calls':5,'retained_calls':25,'functional_warmup_calls':2,'padding_shape':[20000,30000],'padding_dtype':'bfloat16','exp_calls':20,'TASK_QUEUE_ENABLE':'0','pre_window':'AllReduce then exactly one torch.npu.synchronize','interior_host_device_synchronization':False,'per_call_event_timing':False,'interior_helper_operators':False,'workspace_mode':'32 preinitialized isolated signal/inbox workspaces; 30 calls reuse input, weights and output; 2 independent functional epochs outside capture','end_to_end_latency_measured':False,'kernel_instrumented':False}
(out/'metadata.json').write_text(json.dumps(meta,indent=2))
experimental=torch_npu.profiler._ExperimentalConfig(profiler_level=torch_npu.profiler.ProfilerLevel.Level1,l2_cache=False,data_simplification=False)
print(json.dumps({'phase':'CAPTURE','rank':rank,'utc':time.time()}),flush=True)
with torch_npu.profiler.profile(schedule=torch_npu.profiler.schedule(wait=0,warmup=0,active=1,repeat=1,skip_first=0),activities=[torch_npu.profiler.ProfilerActivity.CPU,torch_npu.profiler.ProfilerActivity.NPU],record_shapes=False,profile_memory=False,with_stack=False,on_trace_ready=torch_npu.profiler.tensorboard_trace_handler(str(out/'profiler')),experimental_config=experimental):
    dist.all_reduce(reduction)
    torch.npu.synchronize()
    for _ in range(20):torch.exp(padding,out=padding_out)
    rc=lib.full5_submit30(ctx)
assert rc==0
stage('PROFILER_STOPPED')
assert lib.full5_validate(ctx)==0
stage('CAPTURE_VERIFIED')
(out/'validation.json').write_text(json.dumps(dict(rank=rank,functional_epochs=[1,2],end_signals_checked=30,final_output_verified=True)))
# Collective shutdown before local parsing: a missing CSV must not strand peers.
assert lib.full5_close(ctx)==0
dist.destroy_process_group()
stage('COMM_CLOSED')
paths=list((out/'profiler').glob('*/ASCEND_PROFILER_OUTPUT/kernel_details.csv'))
assert len(paths)==1,('raw kernel_details.csv count',len(paths))
file=paths[0]
with file.open(encoding='utf-8-sig') as f:rows=list(csv.DictReader(f))
name='megamoe_pooled_full5_stage4'
groups={}
def normalize(row):
    def field(*keys):
        return next((row[k].strip() for k in keys if (row.get(k) or '').strip()),'')
    names=[field(k) for k in ['Name','Kernel Name','Op Name','Task Name']]
    row['Name']=name if name in names else next((v for v in names if v),'')
    kind=field('Task Type','Type')
    if kind==row['Name']:kind=''
    row['Type']='AIV_METADATA' if 'AIV_METADATA' in (kind,field('Accelerator Core')) else kind or 'UNSPECIFIED'
    for col in ('Start Time(us)','Duration(us)','Wait Time(us)'):
        row[col]=field('Task '+col,col)
for row in rows:
    normalize(row)
    if row['Name']==name:groups.setdefault(row['Type'],[]).append(row)
assert groups,'target kernel missing from raw profiler'
exps=[r for r in rows if 'exp' in r.get('Name','').lower() and r.get('Type')!='AIV_METADATA']
assert len(exps)==20,('exp kernel count',len(exps))
def desc(v):
    s=sorted(v);pos=(len(s)-1)*.95;lo=math.floor(pos);hi=math.ceil(pos)
    mean=statistics.mean(v);sd=statistics.stdev(v)
    return {'count':len(v),'mean':mean,'median':statistics.median(v),'min':min(v),'max':max(v),'p95':s[lo]+(s[hi]-s[lo])*(pos-lo),'standard_deviation':sd,'standard_deviation_ddof':1,'coefficient_of_variation':sd/mean if mean else None}
analyses=[];samples=[]
for kind,target in groups.items():
    if kind=='AIV_METADATA':continue
    assert len(target)==30,(kind,len(target))
    for r in target:
        assert all(math.isfinite(float(r[k])) and float(r[k])>=0 for k in ['Start Time(us)','Duration(us)'])
        if r['Wait Time(us)'] in ('N/A','NA','-'):r['Wait Time(us)']=''
        if r['Wait Time(us)']:assert math.isfinite(float(r['Wait Time(us)'])) and float(r['Wait Time(us)'])>=0
    target.sort(key=lambda r:float(r['Start Time(us)']))
    padding_end=max(float(r['Start Time(us)'])+float(r['Duration(us)']) for r in exps)
    assert float(target[0]['Start Time(us)'])>=padding_end-1,('padding order violation',padding_end,target[0])
    keep=target[5:]
    entry={'kernel_name':name,'task_type':kind,'accelerator_core':target[0].get('Accelerator Core'),'raw_target_calls':30,'retained':25,'duration_us':desc([float(r['Duration(us)']) for r in keep]),'wait_us':desc([float(r['Wait Time(us)']) for r in keep]) if all(r['Wait Time(us)'] for r in keep) else None,'inter_kernel_gap_us':desc([float(target[i]['Start Time(us)'])-float(target[i-1]['Start Time(us)'])-float(target[i-1]['Duration(us)']) for i in range(1,30)]),'first_target_after_all_padding':True}
    analyses.append(entry)
    for i,r in enumerate(target):samples.append({'rank':rank,'call_index':i,'retained':i>=5,'kernel_name':name,'task_type':kind,'start_us':float(r['Start Time(us)']),'duration_us':float(r['Duration(us)']),'wait_us':float(r['Wait Time(us)']) if r['Wait Time(us)'] else None})
assert analyses
with (out/'kernel-samples.csv').open('w') as f:
    writer=csv.DictWriter(f,fieldnames=list(samples[0]));writer.writeheader();writer.writerows(samples)
result={'status':'PASS','rank':rank,'tokens_per_rank':a.tokens,'raw_profiler_file':str(file.relative_to(out)),'raw_profiler_sha256':hashlib.sha256(file.read_bytes()).hexdigest(),'exp_kernel_records':20,'kernel_details':analyses,'five_pool_completion_calls_checked':30,'functional_epochs_checked':[1,2],'final_output_mathematically_verified':True,'metadata_task_counts':{k:len(v) for k,v in groups.items() if k=='AIV_METADATA'},'utc':time.time()}
(out/'result.json').write_text(json.dumps(result,indent=2))
(out/'process-complete.json').write_text(json.dumps({'status':'PASS','rank':rank,'utc':time.time()}))
print(json.dumps({'phase':'COMPLETE','rank':rank,'tokens':a.tokens,'kernel_details':analyses,'status':'PASS'}),flush=True)
