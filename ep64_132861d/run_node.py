"""Own eight rank processes on one authorized worker. No device resets or locks."""
import json,os,pathlib,signal,subprocess,sys,time,shutil,socket
cfg=json.loads(sys.argv[1]);worker=cfg['physical_worker'];node=cfg['node_rank']
expected='ma-job-4f641ec7-305a-4eee-9f78-2b663351d044'
assert any(expected in v for k,v in os.environ.items() if 'JOB' in k),'wrong ModelArts job'
root=pathlib.Path(cfg['root'])
local=pathlib.Path('/tmp/tilexr')/cfg['operator']/expected/cfg['run_id']/('bs'+str(cfg['tokens']))/('worker-'+str(worker))
local.mkdir(parents=True,exist_ok=False)
final=pathlib.Path(cfg['output'])/'nodes'/('worker-'+str(worker));final.mkdir(parents=True,exist_ok=True)
procs=[];logs=[];killed=False;observed_descendants=set()
def state(status,**extra):
    data={'status':status,'worker':worker,'node_rank':node,'hostname':socket.gethostname(),'tokens':cfg['tokens'],'utc':time.time(),**extra}
    tmp=final/'node-status.json.part';tmp.write_text(json.dumps(data,indent=2));os.replace(tmp,final/'node-status.json')
    return data
def group_pids():
    r=subprocess.run(['ps','-eo','pid=,pgid='],capture_output=True,text=True,timeout=10)
    groups={p.pid for p in procs}
    return {int(line.split()[0]) for line in r.stdout.splitlines() if len(line.split())==2 and int(line.split()[1]) in groups}
def stop_own():
    global killed
    alive=group_pids();observed_descendants.update(alive)
    if alive:
        killed=True
        for p in procs:
            if p.poll() is None:
                try:os.killpg(p.pid,signal.SIGTERM)
                except ProcessLookupError:pass
        deadline=time.monotonic()+12
        while group_pids() and time.monotonic()<deadline:time.sleep(.2)
        for p in procs:
            if p.poll() is None:
                try:os.killpg(p.pid,signal.SIGKILL)
                except ProcessLookupError:pass
        for p in procs:
            try:p.wait(timeout=10)
            except subprocess.TimeoutExpired:pass
        assert not group_pids(),'own child process groups remain live; retry forbidden'
start=time.monotonic();state('PREPARING_RANKS',npu_processes_started=False)
try:
    for name,sha in cfg['binaries'].items():
        path=root/'build'/name
        assert __import__('hashlib').sha256(path.read_bytes()).hexdigest()==sha,'binary identity mismatch: '+name
    board=subprocess.run(['npu-smi','info','-t','board','-i','0'],capture_output=True,text=True,timeout=15)
    hardware=[line.strip() for line in board.stdout.splitlines() if any(k in line for k in ['Product Name','NPU Name','Chip Name','Board ID'])]
    (local/'hardware.json').write_text(json.dumps({'hostname':socket.gethostname(),'worker':worker,'query_exit':board.returncode,'selected_lines':hardware},indent=2))
    health=[]
    for device in range(8):
        h=subprocess.run(['npu-smi','info','-t','health','-i',str(device)],capture_output=True,text=True,timeout=15)
        (local/('health-device'+str(device)+'.log')).write_text(h.stdout+h.stderr)
        health.append({'device':device,'query_exit':h.returncode,'lines':[line.strip() for line in h.stdout.splitlines() if any(k in line for k in ['Health','Warning','Alarm','Fault'])][:8]})
    (local/'health.json').write_text(json.dumps({'health_is_not_launch_gate':True,'devices':health},indent=2))
    for local_rank in range(8):
        env=os.environ.copy();runtime=local/('runtime-rank'+str(node*8+local_rank));runtime.mkdir()
        env['FULL5_LOCAL_RUNTIME']=str(runtime);env['PYTHONPYCACHEPREFIX']=str(runtime/'pycache')
        env['TASK_QUEUE_ENABLE']='0'
        args=[sys.executable,str(root/'perf_rank.py'),'--root',str(root),'--output',str(local/'ranks'),'--node-rank',str(node),'--local-rank',str(local_rank),'--master',cfg['master'],'--torch-port',str(cfg['torch_port']),'--tilexr-port',str(cfg['tilexr_port']),'--domain',str(cfg['domain']),'--tokens',str(cfg['tokens'])]
        out=(local/('rank'+str(local_rank)+'.stdout')).open('wb');err=(local/('rank'+str(local_rank)+'.stderr')).open('wb');logs.extend([out,err])
        p=subprocess.Popen(args,stdout=out,stderr=err,env=env,start_new_session=True)
        procs.append(p)
        state('RUNNING',own_rank_pids=[p.pid for p in procs],npu_processes_started=True)
    deadline=time.monotonic()+720
    while any(p.poll() is None for p in procs):
        observed_descendants.update(group_pids())
        bad=[p.returncode for p in procs if p.poll() is not None and p.returncode!=0]
        if bad:raise RuntimeError('own rank failure: '+str(bad))
        if time.monotonic()>deadline:raise TimeoutError('own rank cohort exceeded 720 seconds')
        time.sleep(1)
    assert all(p.returncode==0 for p in procs),'rank process failure'
    for rank in range(node*8,node*8+8):
        r=local/'ranks'/f'rank{rank:04d}'
        assert json.loads((r/'process-complete.json').read_text())['status']=='PASS'
        assert json.loads((r/'result.json').read_text())['status']=='PASS'
    result=state('PASS',all_own_rank_processes_exited=True,externally_killed=False,elapsed_seconds=time.monotonic()-start)
except Exception as exc:
    stop_own()
    result=state('FAIL',error_type=type(exc).__name__,detail=str(exc)[:350],all_own_rank_processes_exited=not group_pids(),own_processes_killed=killed,confirmed_exit_utc=time.time(),retry_not_before_epoch=time.time()+100 if killed else None,elapsed_seconds=time.monotonic()-start)
finally:
    for f in logs:f.close()
    # Runtime/plog stays local; archive the selected reproducibility evidence once.
    for name in ['hardware.json','health.json','ranks']:
        source=local/name
        if source.is_dir():shutil.copytree(source,final/name,dirs_exist_ok=True)
        elif source.is_file():shutil.copy2(source,final/name)
    for f in local.glob('rank*.stdout'):shutil.copy2(f,final/f.name)
    for f in local.glob('rank*.stderr'):shutil.copy2(f,final/f.name)
print('__FULL5_NODE__'+json.dumps(result),flush=True)
sys.exit(0 if result['status']=='PASS' else 1)
