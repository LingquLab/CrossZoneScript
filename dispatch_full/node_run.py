import concurrent.futures,fcntl,json,os,re,shlex,signal,subprocess,time
from pathlib import Path

root=Path('/dev/shm/dispatch-full-babd8e0-9deb6eb9')
run_id='dispatch-full-9deb-babd8e0-abba-v1'
node=int(os.environ['DISPATCH_NODE_INDEX'])
audit=Path('/dev/shm/dispatch-full-host-9deb6eb9')/run_id
audit.mkdir(parents=True,exist_ok=True)
assert not (audit/'started.json').exists(),'This hardware run already started; inspect saved state before any replay'
started=time.monotonic()
deadline=started+510
container='megamoe_hzy_p257'
tag=b'DISPATCH_FULL_RUN_ID='+run_id.encode()
root_tag=b'DISPATCH_FULL_TASK_ROOT='+str(root).encode()

def owned():
    found={}
    for p in Path('/proc').glob('[0-9]*'):
        try:
            env=(p/'environ').read_bytes().split(b'\0')
            if tag in env and root_tag in env:
                found[int(p.name)]=(p/'stat').read_text().split(') ',1)[1].split()[19]
        except (FileNotFoundError,PermissionError,ProcessLookupError):pass
    return found

def cleanup():
    for signum in (signal.SIGTERM,signal.SIGKILL):
        for pid,start in owned().items():
            try:
                p=Path('/proc')/str(pid)
                if (p/'stat').read_text().split(') ',1)[1].split()[19]==start:os.kill(pid,signum)
            except (FileNotFoundError,ProcessLookupError):pass
        until=time.monotonic()+8
        while owned() and time.monotonic()<until:time.sleep(.25)
        if not owned():break
    return owned()

def usage():
    def one(device):
        p=subprocess.run(['/usr/local/sbin/npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=8)
        if p.returncode:return dict(device=device,state='unknown',pids=[])
        pids=[int(x) for x in re.findall(r'Process id:\s*(\d+)',p.stdout)]
        state='busy' if pids else ('idle' if 'No process in device.' in p.stdout else 'unknown')
        return dict(device=device,state=state,pids=pids)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:return list(pool.map(one,range(8)))

def save(data):
    (audit/'status.json').write_text(json.dumps(data,indent=2))

def interrupted(signum,frame):raise RuntimeError('Supervisor interrupted')
signal.signal(signal.SIGTERM,interrupted)
lease=None
result=dict(node=node,run_id=run_id,status='NOT_STARTED',npu_started=False,windows=[])
try:
    verify="import hashlib,json;from pathlib import Path;r=Path("+repr(str(root))+");assert json.loads((r/'compiled.json').read_text())['status']=='CPU_RUNTIME_AND_DEVICE_COMPILE_PASS';assert (r/'source-sha256.txt').read_text().strip()=='c3c1fbdf805e089ab4eaa86e0f27f1f69ef390355cfeeb43245560c03f92a9b3';p=next((r/'src/deep_gemm').glob('_C*.so'));assert hashlib.sha256(p.read_bytes()).hexdigest()=='3065a6d65f9d9b67a1982528431c9a3c869b59e795936157ed670052f0d962f3'"
    check=subprocess.run(['docker','exec',container,'/usr/local/python3.12.13/bin/python3','-c',verify],capture_output=True,text=True,timeout=15)
    assert check.returncode==0,'Prepared artifact identity check failed'
    lease=open('/tmp/megamoe-eight-npu.lock','a+')
    fcntl.flock(lease,fcntl.LOCK_EX|fcntl.LOCK_NB)
    before=usage();result['before']=before
    assert all(row['state']=='idle' for row in before),'Fresh device gate did not pass'
    (audit/'started.json').write_text(json.dumps(dict(node=node,pid=os.getpid(),run_id=run_id)))
    for index,order in enumerate((0,1,1,0),1):
        assert time.monotonic()<deadline and not (audit/'cancel').exists(),'Hardware window ended or cancelled'
        window='window'+str(index)+'-order'+str(order)
        output=root/'runs'/run_id/window
        args=['/usr/local/python3.12.13/bin/python3',str(root/'src/tests/test_mega_moe.py'),
              '--comm-backend','tilexr','--dispatch-urma-write','--op-mode','full',
              '--tilexr-source',str(root/'sdk'),'--tilexr-install',str(root/'sdk'),
              '--tilexr-domain',str(600+index*10),'--tilexr-rounds','3','--num-processes','8',
              '--hidden','5120','--intermediate-hidden','2304','--num-experts','384','--num-topk','6',
              '--num-shared-experts','1','--num-tokens','32','128','1024','--num-max-tokens-per-rank','1024',
              '--activation-clamp','10','--routing','balanced','--low-latency','1',
              '--combine-policy','urma-v0','--urma-ports','6','--clock-align','1',
              '--align-mode','at-first','--clock-align-lead-us','200000','--skip-baseline','--skip-prof',
              '--measure-timer','--samples-dir',str(output)]
        script='source '+shlex.quote(str(root/'runtime-env.sh'))+' && exec '+shlex.join(args)
        jobenv=dict(os.environ,DISPATCH_FULL_RUN_ID=run_id,DISPATCH_FULL_TASK_ROOT=str(root))
        command=['docker','exec','-e','DISPATCH_FULL_RUN_ID='+run_id,'-e','DISPATCH_FULL_TASK_ROOT='+str(root),
                 '-e','DG_DISPATCH_SOURCE_CONTIGUOUS='+str(order),'-e','WORLD_SIZE=2','-e','RANK='+str(node),
                 '-e','MASTER_ADDR=7.248.102.61','-e','MASTER_PORT='+str(49670+index),
                 '-e','ASCEND_RT_VISIBLE_DEVICES=0,1,2,3,4,5,6,7',container,
                 'timeout','-k','10','150','bash','-lc',script]
        logpath=audit/(window+'.log')
        result.update(status='RUNNING',active_window=window,npu_started=True);save(result)
        with logpath.open('w') as log:
            process=subprocess.Popen(command,env=jobenv,stdout=log,stderr=subprocess.STDOUT)
            known=set()
            while process.poll() is None:
                if time.monotonic()>deadline or (audit/'cancel').exists():raise RuntimeError('Hardware window timeout or cancellation')
                current=owned();known.update(current)
                occupancy=usage()
                if any(row['state']=='unknown' for row in occupancy):raise RuntimeError('Occupancy became unknown')
                foreign=[pid for row in occupancy for pid in row['pids'] if pid not in known and (Path('/proc')/str(pid)).exists()]
                if foreign:raise RuntimeError('External NPU use detected; stopping only this run')
                time.sleep(2)
        if process.returncode:
            lines=logpath.read_text(errors='replace').splitlines()
            result['failure_excerpt']='\n'.join(lines[-14:])[-2200:]
            raise RuntimeError('Full operator worker exit '+str(process.returncode)+' in '+window)
        collect="import json;from pathlib import Path;p=Path("+repr(str(output))+");r=[];[r.extend(json.loads(f.read_text())) for f in sorted(p.glob('rank*_tilexr_dispatch.json'))];print(json.dumps(r))"
        p=subprocess.run(['docker','exec',container,'/usr/local/python3.12.13/bin/python3','-c',collect],capture_output=True,text=True,timeout=15)
        assert p.returncode==0,'Result collection failed'
        rows=json.loads(p.stdout)
        assert len(rows)==24,'Expected 8 ranks times 3 shapes'
        result['windows'].append(dict(index=index,order=order,rows=rows,log=str(logpath)))
        save(result)
    result['status']='PASS'
except BaseException as exc:
    result['status']='FAIL';result['reason']=str(exc)
finally:
    remaining=cleanup();result['owned_remaining']=len(remaining)
    if remaining:result['status']='CLEANUP_UNCONFIRMED'
    try:result['after']=usage()
    except Exception as exc:result['after_error']=type(exc).__name__
    result['window_seconds']=time.monotonic()-started
    save(result)
    if lease is not None:lease.close()
    print(json.dumps(result))
