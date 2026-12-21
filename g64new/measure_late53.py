"""Serial native HCCL and physical TileXR runs with persistent full-rank evidence."""
from connection import *
from control_fanout import fanout
from artifact_identity import artifact_sha256
from collections import Counter
import base64, hashlib, math, statistics, sys, time
from late53_audit import verify_late_records
from late53_identity import expected_products
network=json.loads((evidence/'runtime-network.json').read_text())
mpi=(evidence/'mpi-command.txt').read_text()
case_root=evidence/'cases';case_root.mkdir(exist_ok=True)
identity_file=args.get('build_identity','active-build.json');assert re.fullmatch('[A-Za-z0-9_.-]+',identity_file)
expected_revision=args.get('expected_revision','287edf058f2941e56022a435a21b49ecc74e188d');assert re.fullmatch('[0-9a-f]{40}',expected_revision)
active=json.loads((evidence/identity_file).read_text());assert active['revision']==expected_revision
assert expected_revision=='53c361ce894d20aa1738cc6468010ccb9c98ba10' and identity_file=='late53-off-build.json'
build=active['build'];assert build.startswith(base+'/')
active,product_paths,expected_artifacts=expected_products(evidence,base,args.get('expected_artifacts'))
product_rows=fanout('sha256sum '+shlex.join(product_paths),label='late53-product-identity')
assert all([artifact_sha256(base64.b64decode(row['stdout']).decode(),path) for path in product_paths]==expected_artifacts for row in product_rows), 'late53 Host/kernel identity mismatch'


def call(command,timeout,label):
    p=cloud(0,command,timeout=timeout)
    (case_root/(label+'.out')).write_bytes(p.stdout)
    (case_root/(label+'.err')).write_bytes(p.stderr)
    return p

def collect(outdir,label):
    code="from pathlib import Path;import json,shutil;d=Path("+repr(outdir)+");target=Path("+repr(shared+'/nodes/worker-')+")+str(INDEX)"
    # Each worker writes only its own SFS subtree; input logs remain node-local.
    common=r'''from pathlib import Path
import json,os,shutil
index=os.environ.get('MA_CURRENT_INSTANCE_NAME','').rsplit('worker-',1)[-1]
assert index.isdigit() and int(index)<8
out=Path(OUT);target=Path(SHARED)/'nodes'/('worker-'+index)/'logs'/LABEL
target.mkdir(parents=True,exist_ok=True)
rows=[]
for p in sorted(out.glob('rank*.log')):
 shutil.copy2(p,target/p.name);rows.append(dict(name=p.name,text=p.read_text(errors='replace')))
print('__G64_LOGS__'+json.dumps(rows))'''.replace('OUT',repr(outdir)).replace('SHARED',repr(shared)).replace('LABEL',repr(label))
    saved=fanout(shlex.join(['python3','-c',common]),timeout=90,label=label+'-collect')
    rows=[];dest=case_root/label;dest.mkdir(exist_ok=True)
    for item in saved:
        subset=json.loads(base64.b64decode(item['stdout']).decode().rsplit('__G64_LOGS__',1)[1])
        for row in subset:
            assert re.fullmatch(r'rank\d+\.log',row['name'])
            (dest/row['name']).write_text(row['text'])
        rows+=subset
    assert len(rows)==64 and len({r['name'] for r in rows})==64
    return '\n'.join(r['text'] for r in rows)

def finish(label,result,valid):
    result['status']='PASS' if valid else 'FAIL'
    payload=json.dumps(result,indent=2)
    (case_root/(label+'-summary.json')).write_text(payload)
    p=cloud(0,'mkdir -p '+shared+'/summary; cat > '+shared+'/summary/'+label+'.json',payload.encode())
    assert p.returncode==0,'summary persistence failed'
    print(json.dumps(result),flush=True)
    if not valid:raise SystemExit(2)

def qualification():
    prior=evidence/'qualification.json'
    if prior.exists():
        assert json.loads(prior.read_text())['status']=='PASS';return
    label='official-hccl-aicpu'
    outdir=base+'/results/'+label
    reused=bool(args.get('reuse_existing_qualification',False))
    if reused:
        expected='533f2a43c1c37e5357731881effa10128d7fa331f4a443ae7228705bb515666d'
        p=call('sha256sum '+base+'/hccl-alltoall',30,label+'-existing-binary')
        assert p.returncode==0 and p.stdout.decode().splitlines()[-1].split()[0]==expected, 'existing official binary identity mismatch'
        # Existing launch receipt is unavailable: prove per-rank completion from logs.
        binary=b'';text=collect(outdir,label)
    else:
        p=call('set -e; test ! -e '+outdir+'; test ! -e '+base+'/hccl-test; cp -a /usr/local/Ascend/cann-9.2.2/tools/hccl_test '+base+'/hccl-test; cd '+base+'/hccl-test; export LD_LIBRARY_PATH=/usr/local/openmpi/lib:/usr/local/Ascend/cann-9.2.2/aarch64-linux/lib64:${LD_LIBRARY_PATH:-}; make -j8 MPI_HOME=/usr/local/openmpi ASCEND_DIR=/usr/local/Ascend/cann-9.2.2/aarch64-linux alltoall_test > '+base+'/hccl-test-build.log 2>&1',300,label+'-build')
        assert p.returncode==0,'official HCCL build/precondition failed; inspect logs'
        p=call('python3 -c '+shlex.quote("import base64;print('__BINARY__'+base64.b64encode(open("+repr(base+'/hccl-test/bin/alltoall_test')+",'rb').read()).decode())"),60,label+'-binary')
        assert p.returncode==0
        binary=base64.b64decode(p.stdout.rsplit(b'__BINARY__',1)[1])
        fanout('cat > '+base+'/hccl-alltoall; chmod 700 '+base+'/hccl-alltoall',binary,label=label+'-deploy')
        env={'HCCL_SOCKET_IFNAME':network['nic'],'HCCL_OP_EXPANSION_MODE':'AI_CPU','HCCL_CONNECT_TIMEOUT':'120','HCCL_WHITELIST_DISABLE':'1'}
        command='timeout 300 '+mpi+' '+exports(env)+' '+base+'/rank_runner.sh '+outdir+' '+build+'/install/lib '+base+'/hccl-alltoall -a aicpu_ts -b 1G -e 1G -n 5 -w 2 -c 2 -p 8 -d int32'
        (case_root/(label+'-command.txt')).write_text(command)
        p=call(command,330,label+'-run');text=collect(outdir,label)
    exits=re.findall(r'RUNNER_EXIT rank=(\d+) code=(\d+)',text)
    valid=p.returncode==0 and len(exits)==64 and {int(r) for r,c in exits}==set(range(64)) and all(c=='0' for r,c in exits)
    successes=[l.strip() for l in text.splitlines() if '1073741824' in l and 'success' in l]
    valid=valid and bool(successes)
    result=dict(label=label,returncode=None if reused else p.returncode,rank_count=len(exits),binary_sha256=expected if reused else hashlib.sha256(binary).hexdigest(),results=successes,output_directory=outdir,reused_existing_logs=reused,launch_receipt_available=not reused)
    finish(label,result,valid)
    prior.write_text(json.dumps(dict(status='PASS',job=job,result=result),indent=2))

def exports(env):return ' '.join('-x '+shlex.quote(k+'='+str(v)) for k,v in env.items())

def run(case):
    pipeline_start=time.monotonic()
    label=case['label'];assert re.fullmatch('[a-zA-Z0-9_.-]+',label)
    backend=case.get('backend','tilexr');mode=case.get('mode','perf')
    assert backend in ['hccl','tilexr'] and mode in ['check','perf','profile']
    assert case.get('interleave',0)==0 and case.get('no_credit',1)==1
    driver=case.get('driver','alltoall_verify')
    assert driver in ['alltoall_verify','alltoall_sparse-v1','alltoall_routes-v1','alltoall_routes-v2','alltoall_segments-v1','alltoall_w1cold-v1','alltoall_profile-v1','alltoall_profiletight-v1','alltoall_mainroutes-v1','alltoall_late53-v1','alltoall_splitroutes-v1','alltoall_entry-v1','alltoall_phase-v1']
    assert case.get('group_plan')=='768:768:768:768'
    assert backend=='tilexr' and driver=='alltoall_late53-v1' and mode in ['check','perf'] and case.get('send_window')==1 and case.get('primary_1024',768)==768 and case.get('split_copy',0)==0
    outdir=base+'/results/'+label
    fanout('test -x '+build+'/'+driver+' && test ! -e '+outdir+' && mkdir -p '+outdir,label=label+'-prepare')
    env={'HCCL_SOCKET_IFNAME':network['nic'],'HCCL_OP_EXPANSION_MODE':'AI_CPU','HCCL_CONNECT_TIMEOUT':'120','HCCL_WHITELIST_DISABLE':'1'}
    if backend=='tilexr':env.update(TILEXR_COMM_ID=network['rank0_ip']+':29600',TILEXR_ENABLE_CREDIT_IPC='1',TILEXR_ENABLE_SDMA='1',TILEXR_UDMA_SHARED_QP_COUNT='39',TILEXR_A5_NO_CREDIT='1',TILEXR_A5_INTERLEAVE='0',TILEXR_A5_OVERLAP_COPY='1',TILEXR_A5_PRIMARY_1024='768',VERIFY_REQUIRE_CHECK='1')
    keys={'scan_plan':'VERIFY_SCAN_PLAN','batches':'VERIFY_BATCHES','iterations':'VERIFY_ITERS','gap_us':'VERIFY_CLOCK_GAP_US','first_gap_us':'VERIFY_CLOCK_FIRST_GAP_US','magic_skip':'VERIFY_MAGIC_SKIP','send_window':'TILEXR_A5_SEND_WINDOW','primary_1024':'TILEXR_A5_PRIMARY_1024','group_plan':'VERIFY_GROUP_PLAN','invalid_catchup':'VERIFY_REJECT_CATCHUP','catchup_us':'VERIFY_CATCHUP_US','catchup_raw_cycles':'VERIFY_CATCHUP_RAW_CYCLES','split_copy':'TILEXR_A5_SPLIT_COPY','segment_k':'VERIFY_SEGMENT_K','guard_us':'VERIFY_SEGMENT_GUARD_US'}
    for key,name in keys.items():
        if key in case:env[name]=str(case[key])
    if backend=='tilexr':
        requested=case.get('comm_base_port')
        if requested is not None:assert isinstance(requested,int) and 0<requested<65475
        socket_probe="import socket; s=socket.socket(); s.bind(("+repr(network['rank0_ip'])+","+str(requested+61 if requested is not None else 0)+")); p=s.getsockname()[1]; print('__COMM_SOCKET__'+str(p)); s.close()"
        chosen=call('python3 -c '+shlex.quote(socket_probe),30,label+'-comm-socket')
        assert chosen.returncode==0,'requested actual comm socket unavailable; no MPI launch'
        actual=int(chosen.stdout.decode().rsplit('__COMM_SOCKET__',1)[1].strip());base_port=actual-61
        assert 0<base_port<65475 and base_port+61==actual
        env['TILEXR_COMM_ID']=network['rank0_ip']+':'+str(base_port)
    if backend=='hccl':assert not any(k.startswith('TILEXR_') for k in env)
    if mode=='profile':
        import uuid
        sys.path.insert(0,str(evidence/'sdk/tools/profiling/python'))
        from tilexr_profiling.manifest import mapping_fingerprint
        from tilexr_profiling.collectives import build_collective_expected,collective_capture_id
        mapping=evidence/'mainbc27.mapping.json'
        seed=str(uuid.uuid4())
        env.update(TILEXR_PROFILING_OUTPUT_DIR=outdir+'/profile',TILEXR_PROFILING_CAPTURE_ID=seed,TILEXR_PROFILING_A5_MAPPING_SHA256=mapping_fingerprint(mapping))
        planned=case_root/(label+'-expected');planned.mkdir()
        for ordinal in range(4):
            expected=build_collective_expected(mapping,collective_capture_id(seed,ordinal),64,48)
            (planned/(str(ordinal)+'.json')).write_text(json.dumps(expected,separators=(',',':')))
    rounds=case.get('rounds',12);slots=case.get('window',4)
    command='timeout '+str(case.get('timeout',900))+' '+mpi+' '+exports(env)+' '+base+'/rank_runner.sh '+outdir+' '+build+'/install/lib '+build+'/'+driver+' '+backend+' '+mode+' 1073741824 '+str(rounds)+' '+str(slots)+' '+str(case.get('delay_rank',-1))+' '+str(case.get('delay_ms',20))
    (case_root/(label+'-command.txt')).write_text(command)
    (case_root/(label+'-config.json')).write_text(json.dumps(dict(revision=active['revision'],case=case,env=env,job=job),indent=2))
    p=call(command,case.get('timeout',900)+30,label+'-run');text=collect(outdir,label)
    passes=re.findall(r'PASS rank=(\d+) backend='+backend+' mode='+mode,text)
    exits=re.findall(r'RUNNER_EXIT rank=(\d+) code=(\d+)',text)
    failures=[l[:400] for l in text.splitlines() if re.search(r'FAIL |MISMATCH|A5 Grouped error|cleanup incomplete|timed? ?out',l,re.I)]
    valid=p.returncode==0 and len(passes)==64 and set(map(int,passes))==set(range(64)) and len(exits)==64 and all(c=='0' for r,c in exits) and not failures
    checks=re.findall(r'CHECK rank=(\d+) iteration=(\d+) bytes=1073741824 errors=0',text)
    result=dict(case=case,returncode=p.returncode,pass_rank_count=len(passes),failure_excerpt=failures[:8],output_directory=outdir,green_logs=str(case_root/label))
    valid=valid and verify_late_records(text,case)
    if mode=='check':
        expected_iterations=[1000000,1000001] if case.get('invalid_catchup') else [*range(rounds),1000000]
        valid=valid and len(checks)==64*len(expected_iterations) and {(int(r),int(b)) for r,b in checks}=={(r,b) for r in range(64) for b in expected_iterations}
        result['validated_rounds_per_rank']=(2 if case.get('invalid_catchup') else rounds) if valid else 0
        result['independent_post_probe_rounds_per_rank']=1 if valid else 0
        if case.get('invalid_catchup'):result['invalid_cases_rejected_per_rank']=7 if valid else 0
    else:
        plans=case.get('scan_plan','single').split(';');batches=1 if mode=='profile' else case.get('batches',7);count=len(plans)*batches
        samples=re.findall(r'SAMPLE rank=(\d+) backend='+backend+r' batch=(\d+) event_us=([\d.e+\-]+) wall_us=([\d.e+\-]+)',text)
        valid=valid and len(samples)==64*count and {(int(r),int(b)) for r,b,e,w in samples}=={(r,b) for r in range(64) for b in range(count)}
        extra_profile_probe=driver=='alltoall_profiletight-v1'
        expected_checks={(r,b) for r in range(64) for i in range(count) for b in ([i] if mode=='profile' and not extra_profile_probe else [i,i+1000])}
        expected_check_count=(64 if mode=='profile' and not extra_profile_probe else 128)*count
        if driver in ['alltoall_segments-v1','alltoall_w1cold-v1','alltoall_profile-v1','alltoall_profiletight-v1','alltoall_mainroutes-v1','alltoall_late53-v1','alltoall_splitroutes-v1','alltoall_entry-v1','alltoall_phase-v1']:
            expected_checks|={(r,b) for r in range(64) for b in [0,1000000]}
            expected_check_count+=128
        expected_counter=Counter((r,b) for r in range(64) for b in [0,1000000,*range(count),*range(1000,1000+count)])
        valid=valid and len(checks)==expected_check_count and Counter((int(r),int(b)) for r,b in checks)==expected_counter
        groups=[]
        if len(samples)==64*count:
            for i,plan in enumerate(plans):
                event=[max(float(e) for r,b,e,w in samples if int(b)==j) for j in range(i*batches,(i+1)*batches)]
                wall=[max(float(w) for r,b,e,w in samples if int(b)==j) for j in range(i*batches,(i+1)*batches)]
                valid=valid and all(math.isfinite(x) and x>0 for x in event+wall)
                groups.append(dict(plan=plan,max_rank_event_us=event,max_rank_wall_us=wall,steady_wall_us=statistics.median(wall[-min(4,batches):])))
        if driver in ['alltoall_routes-v1','alltoall_routes-v2','alltoall_segments-v1','alltoall_mainroutes-v1','alltoall_late53-v1','alltoall_splitroutes-v1','alltoall_entry-v1','alltoall_phase-v1']:
            declared=re.findall(r'CONFIG_START rank=(\d+) index=(\d+) label=\S+ send_window=\d+ first_us=\d+ gap_us=\d+ primary_1024=(\d+)',text)
            expected={(r,i,int(plan.split(',')[4])) for i,plan in enumerate(plans) for r in range(64)}
            valid=valid and len(declared)==64*len(plans) and {(int(r),int(i),int(p)) for r,i,p in declared}==expected
        if driver in ['alltoall_splitroutes-v1','alltoall_entry-v1','alltoall_phase-v1']:
            declared_split=re.findall(r'CONFIG_START rank=(\d+) index=(\d+) label=\S+ send_window=1 first_us=\d+ gap_us=\d+ primary_1024=(\d+) split_copy=(\d+)',text)
            expected_split={(r,i,int(plan.split(',')[4]),int(plan.split(',')[5])) for i,plan in enumerate(plans) for r in range(64)}
            valid=valid and len(declared_split)==64*len(plans) and {(int(r),int(i),int(p),int(s)) for r,i,p,s in declared_split}==expected_split
        if driver in ['alltoall_entry-v1','alltoall_phase-v1']:
            entries=re.findall(r'ENTRY rank=(\d+) batch=(\d+) device_markers=([01]) ',text)
            expected_entries={(r,b,int(plans[b//batches].split(',')[6])) for r in range(64) for b in range(count)}
            valid=valid and len(entries)==64*count and {(int(r),int(b),int(d)) for r,b,d in entries}==expected_entries
            snapshots=re.findall(r'ENTRY_MODEL rank=(\d+) batch=(\d+) ',text)
            valid=valid and len(snapshots)==64*count and {(int(r),int(b)) for r,b in snapshots}=={(r,b) for r in range(64) for b in range(count)}
            result['entry_records']=len(entries)
        if driver=='alltoall_phase-v1':
            phase_rows=re.findall(r'PHASE rank=(\d+) batch=(\d+) delta_us=(-?\d+) ',text)
            expected_phase={(r,b,int(plans[b//batches].split(',')[7])) for r in range(64) for b in range(count)}
            valid=valid and len(phase_rows)==64*count and {(int(r),int(b),int(d)) for r,b,d in phase_rows}==expected_phase
            result['phase_records']=len(phase_rows)
        if driver=='alltoall_segments-v1':
            boundary_count=(case.get('iterations',100)-1)//case['segment_k'] if case['segment_k'] else 0
            ends=re.findall(r'SEGMENT_END rank=(\d+) batch=(\d+) K=(\d+) guard_us=\d+ boundaries=(\d+)',text)
            valid=valid and len(ends)==64*count and all(int(k)==case['segment_k'] and int(n)==boundary_count for r,b,k,n in ends)
            shifts=[float(x) for x in re.findall(r'shift_us=([\d.e+\-]+)',text)]
            result['segments']=dict(K=case['segment_k'],boundary_count_per_batch=boundary_count,observed_boundary_records=len(shifts),shift_us_sum=sum(shifts),shift_us_max=max(shifts,default=0),note='Realign wall includes prior segment drain; total SAMPLE wall includes all boundaries and waits; no subtraction')
            valid=valid and len(shifts)==64*count*boundary_count
        if driver=='alltoall_profiletight-v1':
            bindings=re.findall(r'CAPTURE_BIND rank=(\d+) ordinal=(\d+) schedule_iteration=(\d+) role=(i0|formal)',text)
            expected_bindings={(r,i,i,'i0' if i==0 else 'formal') for r in range(64) for i in range(4)}
            valid=valid and len(bindings)==256 and {(int(r),int(i),int(n),role) for r,i,n,role in bindings}==expected_bindings
            result['capture_schedule_iterations']=[0,1,2,3]
            result['diagnostic_scope']='ON attribution only; i0 kernel interval includes planned wait; raw SAMPLE excludes i0 preparation as originally timed and is not an OFF performance result'
        result['timing']=groups
        result['initial_wait_samples']=len(re.findall(r'INITIAL_PACING rank=',text))
        result['clock_model_count']=len(re.findall(r'CLOCK_MODEL rank=',text))
        if case.get('scan_plan') or case.get('gap_us'):
            valid=valid and result['initial_wait_samples']==64*count and result['clock_model_count']>=64 and result['clock_model_count']%64==0
            valid=valid and len(re.findall(r'CLOCK_SCHEDULE rank=',text))==64*count
            valid=valid and len(re.findall(r'CONFIG_END rank=',text))==64*len(plans)
        elapsed=time.monotonic()-pipeline_start
        completed=[]
        for i,plan in enumerate(plans):
            observed={(int(r),int(b)) for r,b,e,w in samples if i*batches<=int(b)<(i+1)*batches}
            checked={(int(r),int(b)) for r,b in checks}
            needed={(r,b) for r in range(64) for b in range(i*batches,(i+1)*batches)}
            probes=set() if mode=='profile' else {(r,b+1000) for r,b in needed}
            if observed==needed and needed|probes<=checked:completed.append(plan)
        unique=len(set(','.join(item.split(',')[1:]) for item in completed)) if case.get('scan_plan') else len(completed)
        result['speed']=dict(prepare_to_collected_s=elapsed,planned_config_trials=len(plans),completed_config_trials=len(completed),unique_configs=unique,seconds_per_trial=elapsed/len(completed) if completed else None,seconds_per_unique_config=elapsed/unique if unique else None,scope='node output preparation through MPI init/warmup/calibration/measurement/full checks and all-rank log persistence; excludes Bridge fetch and final summary copy')
    finish(label,result,valid)

qualification()
for case in args['cases']:run(case)
