"""Green orchestration: idle-only gate, all 64 ranks, immutable kernel, saved evidence."""
from pathlib import Path
import ast,concurrent.futures,hashlib,io,json,os,shlex,subprocess,tarfile,time
HERE=Path(__file__).resolve().parent
operator=os.environ.get('USERNAME') or os.environ.get('USER')
assert operator and all(c.isalnum() or c in '-_' for c in operator)
receipt=json.loads(Path('ep64-132861d-adapter-rebuild2/result.json').read_text(encoding='utf-8'))
assert receipt['ssh_exit']==0 and len(receipt['records'])==1
build=receipt['records'][0];assert build['status']=='PASS'
assert build['binaries']['continuous_bridge.so']['sha256']=='7905470fc15e988a5055537737b9cf7cc61d9b828d14ceafcf7a1568829f96d8'
assert build['binaries']['full5_distributed.o']['sha256']=='bdfa68c7a1127d90dde7678de4fa3a6706b60a0a4f43d14773b178f902c22438'
ssh=Path('C:/Windows/System32/OpenSSH/ssh.exe');key=Path.home()/'.ssh/public_huabei3_fp8.pem'
assert ssh.is_file() and key.is_file()
run_id='full5-132861d-'+time.strftime('%Y%m%d-%H%M%S',time.gmtime())
LOCAL=Path(run_id);LOCAL.mkdir(exist_ok=False)
entry='root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com'
opts=['-o','BatchMode=yes','-o','ConnectTimeout=10','-o','StrictHostKeyChecking=no','-o','UserKnownHostsFile=/dev/null','-i',str(key)]
endpoints=[('10.129.108.50',30106),('10.129.105.223',30107),('10.129.111.243',30114),('10.129.104.160',30115),('10.129.107.70',30116),('10.129.106.187',30117),('10.129.111.251',30118),('10.129.104.188',30119),('10.129.110.103',30120),('10.129.104.218',30121),('10.129.105.49',30108),('10.129.108.117',30109),('10.129.104.52',30110),('10.129.107.191',30111),('10.129.110.113',30112),('10.129.110.244',30113)]
def command(worker,remote):
    if worker==0:return [str(ssh),*opts,'-p','32557',entry,remote]
    ip,port=endpoints[worker]
    proxy=subprocess.list2cmdline([str(ssh),*opts,'-p','32557','-W','%h:%p',entry])
    return [str(ssh),*opts,'-o','ProxyCommand='+proxy,'-p',str(port),'root@'+ip,remote]
def query(worker,script,label,timeout=65,input_bytes=None):
    cmd=command(worker,shlex.join(['python3','-c',script]))
    with (LOCAL/(label+'.stdout')).open('wb') as out,(LOCAL/(label+'.stderr')).open('wb') as err:
        try:p=subprocess.run(cmd,input=input_bytes,stdout=out,stderr=err,timeout=timeout)
        except subprocess.TimeoutExpired:return {'worker':worker,'exit_code':'SSH_TIMEOUT','ok':False}
    content=(LOCAL/(label+'.stdout')).read_text(encoding='utf-8',errors='replace')
    return {'worker':worker,'exit_code':p.returncode,'stdout':content,'ok':p.returncode==0}
# Reuse the exact previously verified occupancy parser and job identity guard.
src=Path('runs/ma-clock-4f641ec7-inventory/1/execution/script.py').read_text(encoding='utf-8')
tree=ast.parse(src)
a=next(n for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='command' for t in n.targets))
probe=ast.literal_eval(a.value.args[0].elts[2])

def inventory(workers):
    stamp=str(int(time.time()));rows=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        jobs={pool.submit(query,w,probe,'occupancy-'+stamp+'-w'+str(w)):w for w in workers}
        for f in concurrent.futures.as_completed(jobs):
            w=jobs[f];r=f.result();node=None
            for line in r.get('stdout','').splitlines():
                if '__CLOCK_NODE__' in line:
                    try:node=json.loads(line.split('__CLOCK_NODE__',1)[1])
                    except ValueError:pass
            ok=r['ok'] and node is not None
            row={'worker':w,'ssh_exit':r['exit_code'],'ok':ok,'idle':node.get('idle',[]) if node else [],'busy':node.get('busy',[]) if node else [],'indeterminate':node.get('indeterminate',list(range(8))) if node else list(range(8))}
            if ok:row['hostname']=node.get('hostname')
            row['all_eight_idle']=ok and sorted(row['idle'])==list(range(8)) and not row['busy'] and not row['indeterminate']
            rows.append(row)
    rows.sort(key=lambda r:r['worker'])
    with (LOCAL/'occupancy.jsonl').open('a',encoding='utf-8') as f:f.write(json.dumps({'utc':time.time(),'rows':rows})+'\n')
    return rows

def wait_idle(selected=None,max_seconds=2400):
    stop=time.monotonic()+max_seconds
    while time.monotonic()<stop:
        start=time.monotonic();rows=inventory(selected if selected is not None else range(16))
        idle={r['worker'] for r in rows if r['all_eight_idle']}
        chosen=None
        if selected is not None:
            if set(selected)<=idle:chosen=selected
        else:
            for group in [list(range(8)),list(range(8,16))]:
                if set(group)<=idle:chosen=group;break
            if chosen is None and len(idle)>=8:chosen=sorted(idle)[:8]
        (LOCAL/'status.json').write_text(json.dumps({'status':'READY' if chosen else 'WAITING_FOR_64_IDLE','utc':time.time(),'idle_cards':sum(len(r['idle']) for r in rows),'selected':chosen,'resource_locks_used':False},indent=2))
        if chosen is not None:return chosen,{'utc':time.time(),'workers':rows,'selected':chosen,'all_64_idle':True}
        time.sleep(max(0,min(60-(time.monotonic()-start),stop-time.monotonic())))
    raise RuntimeError('No completely idle authorized 64-card cohort within the 40-minute gate; no load launched')

# Stage the small test harness atomically before any NPU process is launched.
buf=io.BytesIO()
with tarfile.open(fileobj=buf,mode='w') as tar:
    for name in ['perf_rank.py','run_node.py','perf_aggregate.py']:tar.add(HERE/name,arcname=name,recursive=False)
root=build['root']
stage_script='''import pathlib,sys,tarfile,os,json
root=pathlib.Path(ROOT)
with tarfile.open(fileobj=sys.stdin.buffer,mode='r|') as tar:
 for member in tar:
  assert member.isfile() and pathlib.PurePosixPath(member.name).name==member.name
  f=tar.extractfile(member);assert f is not None
  tmp=root/(member.name+'.part-ep64');tmp.write_bytes(f.read());os.replace(tmp,root/member.name)
print('__STAGED__'+json.dumps({'status':'PASS'}),flush=True)
'''.replace('ROOT',repr(root))
r=query(0,stage_script,'harness-stage',30,input_bytes=buf.getvalue());assert r['ok'] and '__STAGED__' in r['stdout'],'harness staging failed'
# Never restart a killed cohort before all own rank groups exited and 100 s passed.
retry_not_before=0.0
for prior in Path('.').glob('full5-132861d-20*/nodes-bs*.json'):
    for node in json.loads(prior.read_text(encoding='utf-8')):
        state=node.get('result')
        assert state and state.get('all_own_rank_processes_exited') is True, 'previous own rank exit state unresolved; new NPU launch forbidden'
        if state.get('own_processes_killed'):
            assert state.get('confirmed_exit_utc') is not None
            retry_not_before=max(retry_not_before,float(state['confirmed_exit_utc'])+100.0,float(state.get('retry_not_before_epoch') or 0))
(LOCAL/'retry-policy.json').write_text(json.dumps({'minimum_seconds_after_confirmed_own_process_exit':100,'retry_not_before_epoch':retry_not_before,'all_prior_own_rank_processes_exited':True},indent=2))
while time.time()<retry_not_before:
    (LOCAL/'status.json').write_text(json.dumps({'status':'WAITING_FOR_OWN_KILL_COOLDOWN','retry_not_before_epoch':retry_not_before,'utc':time.time()}))
    time.sleep(min(60,retry_not_before-time.time()))
selected=None;results=[];killed_any=False
try:
    for case,tokens in enumerate([256,1024]):
        selected,gate=wait_idle(selected)
        phase=Path(root).parent.parent/'runs'/('20261223_103832_ma-job-4f641ec7-305a-4eee-9f78-2b663351d044')/run_id/('bs'+str(tokens))
        # Windows pathlib must never normalize Linux deployment paths.
        output=str(phase).replace('\\','/')
        master=endpoints[selected[0]][0]
        port_base=45000+(int(time.time())%4000)//4*4
        configs=[];processes=[];files=[]
        for node_rank,worker in enumerate(selected):
            cfg={'root':root,'output':output,'operator':operator,'run_id':run_id,'tokens':tokens,'physical_worker':worker,'node_rank':node_rank,'master':master,'torch_port':port_base,'tilexr_port':port_base+1,'domain':100+case*20,'binaries':{k:v['sha256'] for k,v in build['binaries'].items() if k in ['full5_distributed.o','continuous_bridge.so']}}
            configs.append(cfg)
        # Domain/ports are identical across all ranks and fixed before launch.
        for cfg in configs:
            cfg['domain']=configs[0]['domain']
            assert 1 <= cfg['tilexr_port']+cfg['domain'] <= 65535
            assert cfg['tilexr_port']+cfg['domain']+1010 <= 65535
        plan={'run_id':run_id,'tokens':tokens,'selected_workers':selected,'gate':gate,'configs':configs,'build':build,'resource_locks_used':False}
        (LOCAL/('plan-bs'+str(tokens)+'.json')).write_text(json.dumps(plan,indent=2))
        (LOCAL/'status.json').write_text(json.dumps({'status':'RUNNING','tokens':tokens,'selected_workers':selected,'utc':time.time()},indent=2))
        for cfg in configs:
            remote='source '+shlex.quote(build['toolkit']+'/set_env.sh')+' && export LD_LIBRARY_PATH='+shlex.quote(build['tilexr_prefix']+'/lib64')+':"${LD_LIBRARY_PATH:-}" && '+shlex.join(['python3',root+'/run_node.py',json.dumps(cfg,separators=(',',':'))])
            out=(LOCAL/('bs'+str(tokens)+'-worker'+str(cfg['physical_worker'])+'.stdout')).open('wb');err=(LOCAL/('bs'+str(tokens)+'-worker'+str(cfg['physical_worker'])+'.stderr')).open('wb');files.extend([out,err])
            processes.append((cfg['physical_worker'],subprocess.Popen(command(cfg['physical_worker'],remote),stdout=out,stderr=err)))
        deadline=time.monotonic()+840
        while any(p.poll() is None for w,p in processes):
            if time.monotonic()>deadline:
                raise TimeoutError('Node SSH supervisor still active; no further workload dispatched; inspect saved own node process state before retry')
            time.sleep(1)
        for f in files:f.close()
        nodes=[]
        for worker,p in processes:
            text=(LOCAL/('bs'+str(tokens)+'-worker'+str(worker)+'.stdout')).read_text(encoding='utf-8',errors='replace')
            found=[json.loads(line.split('__FULL5_NODE__',1)[1]) for line in text.splitlines() if '__FULL5_NODE__' in line]
            nodes.append({'worker':worker,'ssh_exit':p.returncode,'result':found[-1] if found else None})
        (LOCAL/('nodes-bs'+str(tokens)+'.json')).write_text(json.dumps(nodes,indent=2))
        assert all(n['ssh_exit']==0 and n['result'] and n['result']['status']=='PASS' for n in nodes),'rank cohort failed; saved node receipts retained; no next workload launched'
        analysis_script='''import subprocess,json
p=subprocess.run(['python3',ROOT+'/perf_aggregate.py',OUTPUT],capture_output=True,text=True,timeout=90)
for line in p.stdout.splitlines():
 if '__FULL5_ANALYSIS__' in line:print(line,flush=True)
if p.returncode:print(json.dumps({'status':'FAIL','phase':'raw profiler aggregation','exit_code':p.returncode}),flush=True)
raise SystemExit(p.returncode)
'''.replace('ROOT',repr(root)).replace('OUTPUT',repr(output))
        r=query(0,analysis_script,'analysis-bs'+str(tokens),110);assert r['ok'],'raw profiler evidence audit failed'
        found=[json.loads(line.split('__FULL5_ANALYSIS__',1)[1]) for line in r['stdout'].splitlines() if '__FULL5_ANALYSIS__' in line]
        assert len(found)==1
        result=found[0];result['tokens_per_rank']=tokens;result['evidence_directory']=output;result['selected_workers']=selected
        results.append(result)
        (LOCAL/('analysis-bs'+str(tokens)+'.json')).write_text(json.dumps(result,indent=2))
    final={'status':'PASS','scope':'Full five-module EP64 continuous performance capture','run_id':run_id,'source_revision':'132861d9c2a93efb76dec0a8b4d0aafbdc50b3ff','cases':results,'all_selected_idle_at_each_launch':True,'resource_locks_used':False,'all_own_workers_exited':True,'end_to_end_latency_measured':False}
except Exception as exc:
    final={'status':'FAIL','scope':'EP64 staged deployment and performance test','run_id':run_id,'error_type':type(exc).__name__,'detail':str(exc)[:650],'completed_cases':len(results),'saved_completed_cases':results,'evidence_directory':str(LOCAL),'no_additional_workload_dispatched':True}
(LOCAL/'result.json').write_text(json.dumps(final,indent=2),encoding='utf-8')
# Full per-rank metrics stay in saved evidence; export compact parallel arrays.
export=dict(final)
for key in ['cases','saved_completed_cases']:
    if key not in export:continue
    export[key]=[]
    for case in final[key]:
        compact={k:v for k,v in case.items() if k not in ['per_rank','hardware']}
        compact['per_rank_metric_columns']=['rank','physical_worker','local_device','mean','median','min','max','p95','standard_deviation','coefficient_of_variation']
        compact['per_rank_duration_us']={task:[[r['rank'],r['physical_worker'],r['local_device']]+[r['task_types'][task]['duration_us'][k] for k in ['mean','median','min','max','p95','standard_deviation','coefficient_of_variation']] for r in case['per_rank']] for task in case['per_rank'][0]['task_types']}
        compact['hardware']=[{'worker':h['worker'],'hostname':h['hostname'],'selected_lines':h['selected_lines']} for h in case['hardware']]
        export[key].append(compact)
body=json.dumps(export)
assert len(body.encode('utf-8'))<=60000,'bounded result exceeded safe export limit; full result saved'
print(body,flush=True)
if final['status']!='PASS':
    import sys
    print(json.dumps(dict(run_id=run_id,detail=final['detail'],completed_cases=len(results),node_files=[p.name for p in LOCAL.glob('nodes-bs*.json')])),file=sys.stderr)
    raise SystemExit(1)
