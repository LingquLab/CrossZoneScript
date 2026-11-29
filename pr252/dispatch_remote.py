"""Execute a single fullmesh case under host/device locks; clean only owned ranks."""
from pathlib import Path
import subprocess,os,sys,json,fcntl,socket,time,signal,re,hashlib
ROOT=Path('/home/ma-user/work/pr252-b12d6fac/ma-0')
name,variant,transport,rows,samples=sys.argv[1:]
rows=int(rows);samples=int(samples)
assert variant in ('baseline','candidate','candidate-trace','pipeline-reference','pipeline-overlap') and transport in ('udma','ccu')
assert rows in (256,4096,4608) and 1<=samples<=16
work=ROOT/'runs'/name;work.mkdir(parents=True,exist_ok=False)
result={'case':name,'variant':variant,'transport':transport,'rows':rows,'samples':samples,'devices':list(range(8)),'deviceTestsRun':False,'cleanupConfirmed':False}
fds=[];processes=[];outputs=[];stop=False
def stopped(sig,frame):
    global stop
    stop=True
for sig in (signal.SIGINT,signal.SIGTERM,signal.SIGHUP):signal.signal(sig,stopped)
def occupancy(tag,allowed=()):
    states=[]
    for device in range(8):
        p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=15)
        text=p.stdout+p.stderr;(work/(tag+'-%d.log'%device)).write_text(text)
        pids=list(map(int,re.findall(r'Process id\s*:\s*(\d+)',p.stdout)))
        recognized=bool(pids) or 'No process in device.' in p.stdout
        foreign=[pid for pid in pids if pid not in allowed]
        # Container PID namespaces can hide real host owners. Unknown owners
        # remain busy; only explicitly absent-PID diagnostics are retained.
        states.append({'device':device,'exitCode':p.returncode,'recognized':recognized,'pids':pids,'foreign':foreign})
    return states
def finish():
    for p in processes:
        if p.poll() is None:
            try:os.killpg(p.pid,signal.SIGTERM)
            except ProcessLookupError:pass
    deadline=time.monotonic()+75
    while any(p.poll() is None for p in processes) and time.monotonic()<deadline:time.sleep(.2)
    for p in processes:
        if p.poll() is None:
            result['forcedExit']=True
            try:os.killpg(p.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            try:p.wait(timeout=10)
            except subprocess.TimeoutExpired:result['terminationUnconfirmed']=True
try:
    for path in ['/tmp/tilexr-ccu-host.lock']+['/tmp/shmem-benchmark-npu-locks/npu-%d.lock'%i for i in range(8)]:
        fd=os.open(path,os.O_RDWR);fds.append(fd);fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
    result['preOccupancy']=occupancy('pre')
    assert all(s['exitCode']==0 and s['recognized'] and not s['pids'] for s in result['preOccupancy']),'devices busy or unknown'
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    env=dict(os.environ)
    rootinfo=os.environ.get('PR252_ROOTINFO_PATH','/etc/hccl_rootinfo.json')
    env.update(TILEXR_COMM_ID='127.0.0.1:%d'%port,TILEXR_MOONEP_DISPATCH_AIV_CORE_COUNT='8',
        TILEXR_CCU_HCCL_ROOT_INFO_PATH=rootinfo,TILEXR_UDMA_ROOTINFO_PATH=rootinfo,
        TILEXR_ENABLE_IPC='1',TILEXR_UDMA_USE_PEER_MEM='0',TILEXR_ENABLE_CREDIT_IPC='0',TILEXR_ENABLE_SDMA='0',
        TILEXR_CCU_DIRECT_RESOURCE_WINDOW_REGISTRATION_MODE='ra_ctx',TILEXR_CCU_DIRECT_FORCE_PEER_ENDPOINTS='1',
        TILEXR_CCU_DIRECT_LOWER_LAYER_PFE_OFFSET_SOURCE='hcomm_die',TILEXR_CCU_DIRECT_LOWER_LAYER_PFE_PARTITION='hcomm',
        TILEXR_CCU_DIRECT_LOWER_LAYER_WQE_MODE='hcomm_cap',
        MOONEP_CCU_MS_LOOPS=os.environ.get('PR252_MS_LOOPS','0'),MOONEP_CCU_MS_BANKS=os.environ.get('PR252_MS_BANKS','0'),
        ASCEND_PROCESS_LOG_PATH=str(work/'plog'))
    env['LD_LIBRARY_PATH']=str(ROOT/(variant+'-install/lib'))+':'+str(ROOT/(variant+'-install/lib64'))+':'+env.get('LD_LIBRARY_PATH','')
    for key in ('MOONEP_CCU_PHASE_TRACE','MOONEP_CCU_SHUFFLE_ROUTES','MOONEP_CCU_MIXED_ROUTES','LD_PRELOAD'):env.pop(key,None)
    if os.environ.get('PR252_PHASE_TRACE')=='1':env['MOONEP_CCU_PHASE_TRACE']='1'
    if os.environ.get('PR252_PACKET_TOKENS'):env['MOONEP_CCU_PACKET_TOKENS']=os.environ['PR252_PACKET_TOKENS']
    else:env.pop('MOONEP_CCU_PACKET_TOKENS',None)
    if os.environ.get('PR252_MIXED_ROUTES')=='1':env['MOONEP_CCU_MIXED_ROUTES']='1'
    if os.environ.get('PR252_SHUFFLE_ROUTES')=='1':env['MOONEP_CCU_SHUFFLE_ROUTES']='1'
    (work/'environment.json').write_text(json.dumps({k:v for k,v in env.items() if k.startswith(('TILEXR_','MOONEP_CCU_','LD_'))},indent=2))
    for rank in range(8):
        output=(work/('rank%d.log'%rank)).open('w');outputs.append(output)
        processes.append(subprocess.Popen([str(ROOT/(variant+'-probe')),str(rank),str(rank),transport,str(rows),str(samples),'normal'],stdout=output,stderr=subprocess.STDOUT,env=env,start_new_session=True))
        if rank==0:time.sleep(.3)
    result['ownedPids']=[p.pid for p in processes];result['deviceTestsRun']=True
    (work/'owned-pids.json').write_text(json.dumps(result['ownedPids']))
    deadline=time.monotonic()+300;failure=None
    while any(p.poll() is None for p in processes) and time.monotonic()<deadline and not stop:
        if any(p.poll() not in (None,0) for p in processes):
            if failure is None:failure=time.monotonic()
            if time.monotonic()-failure>70:break
        time.sleep(.25)
    if any(p.poll() is None for p in processes):result['incompleteExecution']=True;finish()
    for output in outputs:output.close()
    result['exitCodes']=[p.returncode for p in processes];result['rankChecks']=[];raw=[]
    for rank in range(8):
        text=(work/('rank%d.log'%rank)).read_text(errors='replace')
        sampleRows=[dict((k,float(v) if '.' in v or 'e' in v.lower() else int(v)) for k,v in re.findall(r'(\w+)=([0-9.eE+-]+)',line)) for line in text.splitlines() if line.startswith('dispatch_sample ')]
        raw+=sampleRows
        cleanup=re.findall(r'^(?:dispatch_cleanup name=\S+|ccu_send_cleanup rank=\d+ name=\S+|ccu_runtime_cleanup name=\S+) ret=(-?\d+)$',text,re.M)
        status={'rank':rank,'exitCode':processes[rank].returncode,'samples':len(sampleRows),
            'payloadGuardStatusPassed':len(sampleRows)==samples and all(not any(s[k] for k in ('bad','guardBad','status','kernelStatus')) for s in sampleRows),
            'exitMarkerPassed':'dispatch_exit rank=%d original=0 cleanup=0 expectedFailure=0'%rank in text,
            'cleanupCallsPassed':bool(cleanup) and not any(map(int,cleanup)),
            'ccuContextCleanupPassed':transport!='ccu' or 'dispatch_context_cleanup confirmed=1 ' in text,
            'errors':[line[:650] for line in text.splitlines() if any(term in line.lower() for term in ['dispatch_error','failed','error ret','ret=-'])][-5:]}
        result['rankChecks'].append(status)
    (work/'samples.json').write_text(json.dumps(raw,indent=2))
    result['configurationRows']=[line for line in (work/'rank0.log').read_text(errors='replace').splitlines() if line.startswith('dispatch_config ')]
    result['postOccupancy']=occupancy('post')
    result['remainingOwnedPids']=[p.pid for p in processes if Path('/proc/%d'%p.pid).exists()]
    result['cleanupConfirmed']=not result.get('forcedExit') and not result.get('incompleteExecution') and not result['remainingOwnedPids'] and all(s['exitCode']==0 and s['recognized'] and not s['pids'] for s in result['postOccupancy']) and all(s['exitCode']==0 and s['payloadGuardStatusPassed'] and s['exitMarkerPassed'] and s['cleanupCallsPassed'] and s['ccuContextCleanupPassed'] for s in result['rankChecks'])
except Exception as error:result.update(errorClass=type(error).__name__,detail=str(error)[:1000])
finally:
    if any(p.poll() is None for p in processes):finish()
    for output in outputs:
        if not output.closed:output.close()
    (work/'result.json').write_text(json.dumps(result,indent=2))
    for fd in reversed(fds):os.close(fd)
print(json.dumps(result))
raise SystemExit(0 if result['cleanupConfirmed'] else 1)
