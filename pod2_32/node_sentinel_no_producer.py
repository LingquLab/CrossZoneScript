"""仅使用一张空闲卡，复现原Torch双bank初始化并执行无producer探测。"""
import argparse
import ctypes as ct
import hashlib
import json
import os
from pathlib import Path
import shlex
import subprocess as sp
import sys

ROOT=Path('/home/cyj/combine32-compare')
SOURCE=ROOT/'tilexr-reduce1216'
PIN='c6b9053535e338f7173e74f3f0a4aa84900bfc06'
FOLDER=ROOT/'tilexr1216/correctness/no-producer-v2'


def compile_probe():
    saved=json.loads((SOURCE/'ep32-build-source.json').read_text())
    assert saved['original_revision']==PIN
    assert all(hashlib.sha256((SOURCE/name).read_bytes()).hexdigest()==value for name,value in saved['kernel_sha256'].items())
    metas=[json.loads(path.read_text())['compiler_options'] for path in
        (ROOT/'tilexr-reduce1216-work/jit').rglob('meta.json') if path.parent.name.startswith('mega_moe_dispatch_urma.')]
    archs={row['arch'] for row in metas};assert len(archs)==1
    toolkit=Path(os.environ['ASCEND_HOME_PATH'])
    command=[str(toolkit/'bin/bisheng'),'-O3','--npu-arch=dav-'+str(archs.pop()),'--cce-aicore-only',
        '-mllvm','-enable-hiipu-vf-loop-unroll','-mllvm','-cce-aicore-dcpreload-args=false',
        '--cce-disable-vf-stack-reserved-ubuf','-std=c++17','-DDEEP_GEMM_DISPATCH_TIMER=0',
        '-DDEEP_GEMM_DISPATCH_TILEXR=1','-DDEEP_GEMM_TILEXR_OP_MODE=2','-DDEEP_GEMM_COMBINE_SENTINEL=1',
        '-I'+str(SOURCE/'deep_gemm/include'),'-I'+str(ROOT/'tilexr-reduce1216-work/TileXR/include'),
        '-I'+str(toolkit/'aarch64-linux/asc/include/adv_api'),str(FOLDER/'sentinel_no_producer.asc'),
        '-o',str(FOLDER/'probe.rel.o')]
    for index,args in enumerate((command,[str(toolkit/'bin/ld.lld'),'-m','aicorelinux','-Ttext','0','--no-mmap-output-file',str(FOLDER/'probe.rel.o'),'-o',str(FOLDER/'probe.o')])):
        result=sp.run(args,capture_output=True,text=True,timeout=180)
        (FOLDER/f'compile-{index}.log').write_text(result.stdout+'\n'+result.stderr)
        errors=[line[:300] for line in (result.stdout+'\n'+result.stderr).splitlines() if 'error:' in line]
        assert result.returncode==0,'NO_PRODUCER_COMPILE_FAILED_'+json.dumps(errors[:3])


def run_inside(device):
    import torch
    compile_probe()
    torch.npu.set_device(device)
    torch.empty(1,device='npu')
    lib=ct.CDLL('libascendcl.so')
    declarations={
        'aclrtCreateStream':[ct.POINTER(ct.c_void_p)],'aclrtDestroyStream':[ct.c_void_p],
        'aclrtBinaryLoadFromFile':[ct.c_char_p,ct.c_void_p,ct.POINTER(ct.c_void_p)],
        'aclrtBinaryGetFunction':[ct.c_void_p,ct.c_char_p,ct.POINTER(ct.c_void_p)],
        'aclrtBinaryUnLoad':[ct.c_void_p],
        'aclrtLaunchKernelWithHostArgs':[ct.c_void_p,ct.c_uint32,ct.c_void_p,ct.c_void_p,ct.c_void_p,ct.c_size_t,ct.c_void_p,ct.c_uint32],
        'aclrtSynchronizeStream':[ct.c_void_p],
        'aclrtMemset':[ct.c_void_p,ct.c_size_t,ct.c_int32,ct.c_size_t]}
    for name,args in declarations.items():
        function=getattr(lib,name);function.argtypes=args;function.restype=ct.c_int
    def acl(name,*args):
        code=getattr(lib,name)(*args)
        assert code==0,name+'_FAILED_'+str(code)
    binary,stream,kernel=ct.c_void_p(),ct.c_void_p(),ct.c_void_p()
    acl('aclrtBinaryLoadFromFile',str(FOLDER/'probe.o').encode(),None,ct.byref(binary))
    acl('aclrtBinaryGetFunction',binary,b'sentinel_no_producer',ct.byref(kernel))
    acl('aclrtCreateStream',ct.byref(stream))
    class Args(ct.Structure):
        _fields_=[('banks',ct.c_void_p),('status',ct.c_void_p),('bank',ct.c_uint32),('mode',ct.c_uint32)]
    rows=[]
    try:
        banks=torch.empty((2,7,256,5120),dtype=torch.int16,device='npu')
        status=torch.zeros(512*128+3,dtype=torch.int32,device='npu')
        bank=0
        cases=[(repeat,mode) for repeat,order in enumerate(((-1,0,1),(1,0,-1),(-1,1,0))) for mode in order]
        for repeat,mode in cases:
            status.zero_();torch.npu.synchronize()
            # 与原域桥相同，先aclrtMemset零，再执行Torch fill_及原来的全量校验。
            size=banks.numel()*banks.element_size()
            acl('aclrtMemset',banks.data_ptr(),size,0,size)
            banks.fill_(0x7fc0)
            initial_all_sentinel=bool((banks==0x7fc0).all().item())
            assert initial_all_sentinel
            torch.npu.synchronize()
            if mode>=0:
                args=Args(banks.data_ptr(),status.data_ptr(),bank,mode)
                acl('aclrtLaunchKernelWithHostArgs',kernel,1,stream,None,ct.byref(args),ct.sizeof(args),None,0)
                acl('aclrtSynchronizeStream',stream)
            values=status.cpu().tolist()
            if mode>=0:assert values[512*128+1]==0x53504e50,'NO_PRODUCER_KERNEL_COMPLETION_MARKER_MISSING'
            false_tokens=[token for token in range(512) if values[token*128]!=0]
            samples=[]
            for token in false_tokens[:4]:
                ready=values[token*128]
                slots=[dict(slot=slot,samples=values[token*128+1+slot*20:token*128+1+(slot+1)*20]) for slot in range(6) if ready&(1<<slot)]
                samples.append(dict(pass_index=token//256,token=token%256,ready=ready,slots=slots[:2]))
            after=banks[bank,:6,:,255::256].cpu()
            wrong=int((after!=0x7fc0).sum());zeros=int((after==0).sum())
            row=dict(stage='NO_PRODUCER_SCENARIO',bank=bank,initial_all_sentinel=True,
                source_revision=PIN,tokens=256,topk=6,hidden=5120,producers=0,
                repeat=repeat,mode={-1:'NO_PROBE',0:'NOTALLOC_DROP',1:'NORMAL_FIRST_VICTIM'}[mode],
                false_ready_tokens=len(false_tokens),false_ready_routes=sum(values[token*128].bit_count() for token in false_tokens),
                post_probe_tail_non_sentinel=wrong,post_probe_tail_zero=zeros,samples=samples,
                passes=[dict(pass_index=index,
                    false_ready_tokens=sum(values[(index*256+token)*128]!=0 for token in range(256)),
                    sampled_zero_tails=sum(values[(index*256+token)*128+122] for token in range(256)),
                    sampled_non_sentinel_tails=sum(values[(index*256+token)*128+123] for token in range(256))) for index in range(2)] if mode>=0 else [],
                notalloc_drop_enum=values[512*128] if mode>=0 else None,
                normal_first_victim_enum=values[512*128+2] if mode>=0 else None,probe_expected_ready=0)
            rows.append(row);print(json.dumps(row),flush=True)
        del banks,status
    finally:
        acl('aclrtDestroyStream',stream);acl('aclrtBinaryUnLoad',binary)
    (FOLDER/'scenarios.json').write_text(json.dumps(rows,indent=2))


def run_host(device):
    import fcntl
    assert (ROOT/'tilexr1216/PERFORMANCE.PAUSED').is_file()
    log=FOLDER/'image-run.log'
    if log.exists():
        receipt=FOLDER/'receipt.json'
        assert receipt.is_file(),'NO_PRODUCER_PRIOR_EXECUTION_REQUIRES_RECOVERY'
        return dict(json.loads(receipt.read_text()),reused=True)
    probe=sp.run(['timeout','5','npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=7)
    if probe.returncode or 'No process in device.' not in probe.stdout:
        return dict(stage='NO_PRODUCER_NOT_IDLE',device=device)
    with (ROOT/'eight-npu.lock').open('a') as lock:
        try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:return dict(stage='NO_PRODUCER_TASK_LOCK_BUSY',device=device)
        script='set -eo pipefail\nsource '+shlex.quote(str(ROOT/'tilexr1216/recipe/run-env.sh'))+'\n'
        script+='python3 '+shlex.quote(str(Path(__file__)))+' --inside --device '+str(device)+'\n'
        with log.open('x') as stream:
            result=sp.run(['timeout','-k','20s','600s','bash','/home/cyj/verified32-sentinel/run-image.sh','/bin/bash','-c',script],stdout=stream,stderr=sp.STDOUT,timeout=630)
    text=log.read_text(errors='replace')
    if result.returncode:
        selected=[line[:350] for line in text.splitlines() if 'AssertionError:' in line or 'Error:' in line]
        raise RuntimeError('NO_PRODUCER_RUN_FAILED_'+json.dumps(selected[-3:]))
    rows=[json.loads(line) for line in text.splitlines() if line.startswith('{')]
    scenarios=[row for row in rows if row.get('stage')=='NO_PRODUCER_SCENARIO']
    assert len(scenarios)==9
    assert not any('/home/cyj/verified32-sentinel/.image-run.' in line for line in Path('/proc/self/mountinfo').read_text().splitlines())
    receipt=dict(stage='NO_PRODUCER_RESULTS',device=device,source_revision=PIN,scenarios=scenarios,
        false_readiness_without_producer=any(row['false_ready_tokens'] for row in scenarios),temporary_mounts=0,
        limitation='Negative result does not reproduce full benchmark cache pressure')
    (FOLDER/'receipt.json').write_text(json.dumps(receipt,indent=2))
    return receipt


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--inside',action='store_true')
    parser.add_argument('--device',type=int,choices=range(8),required=True);args=parser.parse_args()
    try:
        if args.inside:run_inside(args.device)
        else:print(json.dumps(run_host(args.device)),flush=True)
    except Exception as error:
        print('NO_PRODUCER_ERROR '+type(error).__name__+': '+str(error)[:1500],file=sys.stderr)
        raise SystemExit(1)
