import datetime,hashlib,json,os,pathlib,re,shlex,shutil,signal,socket,subprocess,sys,zipfile
B=pathlib.Path('/root/deepep-build-validation/pr85-put1-1cf505d-host188-v2')
T=B/'latency-v2'/('BS'+str(BATCH))/OPERATION;T.mkdir(parents=True,exist_ok=False)
testdir=T/'runner/tests/elastic';testdir.mkdir(parents=True)
s={'revision':REVISION,'host':'90.90.93.188','root':str(T),'B':BATCH,'operation':OPERATION,'status':'PREPARING','device_test_launched':False,'protocol':'PUT1','commands':[],'profiling':True,'speculative_scalar_patch_applied':False}

def save(): (T/'qualification-result.json').write_text(json.dumps(s,indent=2))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def run(stage,args,timeout,env=None,cwd=None):
    s['stage']=stage;save()
    with (T/(stage+'.log')).open('wb') as out:
        p=subprocess.Popen(args,env=env,cwd=cwd,stdout=out,stderr=subprocess.STDOUT,start_new_session=True)
        s['commands'].append({'stage':stage,'pid':p.pid,'started_utc':datetime.datetime.now(datetime.timezone.utc).isoformat()});save()
        try:rc=p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid,signal.SIGTERM)
            try:p.wait(timeout=10)
            except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);p.wait(timeout=10)
            rc=124
    s['commands'][-1]['exit']=rc;save()
    if rc:
        lines=(T/(stage+'.log')).read_text(errors='replace').splitlines()
        ids=[i for i,x in enumerate(lines) if re.search(r'error:|RuntimeError:|AssertionError:|ValueError:|ModuleNotFoundError:|FileNotFoundError:',x)]
        i=ids[0] if ids else max(0,len(lines)-5)
        s['first_error']=[x[:450] for x in lines[max(0,i-1):i+5]]
        compiler=list(dict.fromkeys(x.strip() for x in lines if re.match(r'/[^\n]+:\d+:\d+: (?:fatal )?error:',x.strip())))
        s['compiler_errors']=[x[:550] for x in compiler[:5]]
        s['exception_messages']=[x[:450] for x in lines if re.search(r'^(?:FileNotFoundError|ModuleNotFoundError|RuntimeError|AssertionError|ValueError|ImportError):',x)][:4]
        raise RuntimeError(stage+' failed; no retry')
try:
    br=json.loads((B/'build-result.json').read_text());assert br['status']=='WHEEL_BUILT' and br['revision']==s['revision']
    wheel=pathlib.Path(br['wheel']);assert sha(wheel)==br['wheel_sha256']=='c20bf0cb4b7b8cbe2dcafed88bc582723eb07b7dc026282df546fcffe5d973dc'
    env=os.environ.copy()
    for k in ['PYTHONPATH','ASCEND_RT_VISIBLE_DEVICES','ASCEND_VISIBLE_DEVICES','CUDA_VISIBLE_DEVICES']:env.pop(k,None)
    env.update(PYTHONNOUSERSITE='1',TORCH_DEVICE_BACKEND_AUTOLOAD='0',DEEPEP_LL_BACKEND='rdma',EP_JIT_CACHE_DIR=str(T/'jit-cache'),DJ_DISABLE_CACHE_FALLBACK='1',DEEPEP_LL_RUN_REVISION=s['revision'],DEEPEP_LL_RUN_DIRTY='false')
    oldpy=br['build_python'];py=B/'runtime/bin/python'
    assert py.is_file(), 'Verified runtime missing; no build/install'
    # Inherit dependencies, while the new wheel remains first on sys.path.
    oldsite=pathlib.Path(oldpy).parent.parent/'lib/python3.11/site-packages'
    site=B/'runtime/lib/python3.11/site-packages';(site/'pr85-dependencies.pth').write_text(str(oldsite)+chr(10))
    package=site/'deep_ep'
    with zipfile.ZipFile(wheel) as z:
        for name in z.namelist():
            if name.startswith('deep_ep/') and not name.endswith('/'):
                assert sha(site/name)==hashlib.sha256(z.read(name)).hexdigest(),'Installed wheel mismatch: '+name
    sdk=pathlib.Path(br['SHMEM_ROOT']);assert sha(sdk/'deepep-sdk.json')==br['sdk_manifest_sha256']
    libs=['libshmem.so','libshmem_utils.so','aclshmem_bootstrap_config_store.so','aclshmem_bootstrap_uid.so']
    for name in libs:assert sha(sdk/'lib'/name)==sha(package/'.libs'/name),'Runtime SDK mismatch: '+name
    def headers(root):return {p.relative_to(root).as_posix():sha(p) for p in root.rglob('*') if p.is_file() and p.suffix in {'.h','.hpp','.inc'}}
    expected={}
    for part in ['include','src']:
        expected.update({part+'/'+k:v for k,v in headers(sdk/part).items()})
    assert expected==headers(package/'_kernel_src/shmem') and expected,'JIT SDK identity mismatch'
    s.update(python=str(py),package=str(package),wheel_sha256=sha(wheel),sdk_manifest_sha256=br['sdk_manifest_sha256'],jit_sdk_header_count=len(expected),installed_identity=True)
    for helper in (B/'source/tests/elastic').glob('*.py'): shutil.copyfile(helper,testdir/helper.name)
    st=(B/'source/tests/elastic/test_ep_low_latency.py').read_text()
    assert 'if not 0 < args.num_tokens <= m <= 256:' in st
    st=st.replace('if not 0 < args.num_tokens <= m <= 256:', 'if not 0 < args.num_tokens <= m <= 512:')
    st=st.replace('values[:, 0], values[:, 1] = sources // 16, sources % 16', 'values[:, 0], values[:, 1] = sources % 16, tokens // 256')
    st=st.replace('values[:, 2], values[:, 3] = tokens // 16, tokens % 16', 'values[:, 2], values[:, 3] = (tokens // 16) % 16, tokens % 16')
    st=st.replace('ids = (block[:, 0].to(torch.int64) * 16 + block[:, 1].to(torch.int64)) * args.num_tokens', 'ids = block[:, 0].to(torch.int64) * args.num_tokens + block[:, 1].to(torch.int64) * 256')
    (testdir/'qualification_st.py').write_text(st)
    s['st_sha256']=sha(testdir/'qualification_st.py')
    s['harness_adaptation']='temporary capacity512 CLI and four FP8-exact hex digits for EP16/token0..511; payload/scale oracle remains exact'

    wrapper=TEST_WRAPPER
    if OPERATION=='combine':
        wrapper=wrapper.replace("if __name__=='__main__':st.main()", "original_sample=st.sample_operation\ndef sample(*a,**kw):\n    return None if a[4]=='dispatch' else original_sample(*a,**kw)\nst.sample_operation=sample\nif __name__=='__main__':st.main()")
    (testdir/'run_put1.py').write_text(wrapper)
    prefix='source '+shlex.quote(br['cann_root']+'/set_env.sh')+' >/dev/null\nexec '
    args=[str(py),str(testdir/'run_put1.py'),'--backend','rdma','--num-processes','16','--num-nodes','1','--num-tokens',str(BATCH),'--num-max-tokens-per-rank',str(BATCH),'--hidden','3584','--num-topk','8','--num-experts','384','--dtype','fp8','--fp8-scale-dtype','int32','--do-cpu-sync','0','--route','normal','--seed','1','--correctness-repeats','3','--warmup','10','--num-iters','100','--perf-tail','50','--clock-align','--clock-align-mode',('graph' if OPERATION=='dispatch' else 'stream'),'--clock-align-replays','1','--clock-align-calibration-windows','4','--clock-align-calibration-gap-secs','20','--clock-align-samples','64','--clock-align-lead-us','2000000','--clock-align-interval-us','10000','--clock-align-graph-exp-prefix','100','--delay-rows','118260','--delay-cols','30720','--output-dir',str(T/'outputs'),'--run-name','latency','--group-backend','tcpstore']
    if OPERATION=='dispatch':args.append('--dispatch-only')
    run('cpu-helper-import',['bash','--noprofile','--norc','-c',prefix+shlex.join([str(py),'-c',"import runpy; runpy.run_path('test_dispatch.py')"])],30,env,testdir)
    run('cpu-plan',['bash','--noprofile','--norc','-c',prefix+shlex.join(args+['--plan'])],30,env,testdir)
    devices=[]
    for i in range(16):
        p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(i)],capture_output=True,text=True,timeout=10)
        devices.append({'device':i,'idle':p.returncode==0 and bool(re.search(r'NPU ID\s*:',p.stdout)) and not re.search(r'Process id\s*:\s*\d+',p.stdout,re.I)})
    s['pre_occupancy']=devices;save();assert all(x['idle'] for x in devices),'Fresh16idle not established; no test'
    def port():
        with socket.socket() as sock:sock.bind(('127.0.0.1',0));return sock.getsockname()[1]
    master=port();shmem=port()
    args+=['--master-addr','127.0.0.1','--master-port',str(master),'--shmem-ip-port','tcp://127.0.0.1:'+str(shmem)]
    s.update(device_test_launched=True,test_argv=args);save()
    run(OPERATION+'-latency',['bash','--noprofile','--norc','-c',prefix+shlex.join(args)],600,env,testdir)
    summary=T/'outputs/latency/summary.json';report=json.loads(summary.read_text())
    assert report['status']=='completed' and report['world_size']==16 and report['result_count']==1
    assert report['results'][0]['correctness']=='passed'
    contracts=[json.loads((summary.parent/('put1-contract-rank-%03d.json'%i)).read_text()) for i in range(16)]
    assert all(x['checks']>=4 and x['banks_reused'] for x in contracts)
    loaded=[json.loads((summary.parent/('loaded_rank_%03d.json'%i)).read_text()) for i in range(16)]
    expectedlibs={sha(package/'_C.cpython-311-x86_64-linux-gnu.so'),sha(package/'libdeepep_kernels.so'),sha(package/'.libs/libshmem.so'),sha(package/'.libs/aclshmem_bootstrap_config_store.so')}
    assert all(set(x['libraries'].values())==expectedlibs for x in loaded),'Loaded native identity mismatch'
    committed=list((T/'jit-cache').rglob('.committed'));assert committed,'Target JIT cache absent'
    import csv,math,statistics
    case=report['results'][0];perf=case[OPERATION];ranks=perf['ranks']
    assert len(ranks)==16 and sorted(x['rank'] for x in ranks)==list(range(16))
    assert perf['perf_tail']==50
    assert all(x['samples']==50 and len(x['kernel_us'])==100 for x in ranks)
    accept_keys=['records_complete','all_cores_waited','no_early_release']
    model_api=__import__('runpy').run_path(str(B/'source/deep_ep/utils/ll_clock_model.py'))
    def clock_ok(c):
        model_api['validate_models'](c['models'],16)
        assert c['model']['residual_validated'] is True
        a=c['acceptance']
        assert all(a[k] is True for k in accept_keys)
        assert a['replays_verified']==1 and a['count_outputs_checked']==100
        assert c['iterations']==100 and c['interval_us']==200 and c['exp_prefix_repeats']==100
        assert c['performance'] is not None
    if OPERATION=='dispatch':
        clock_ok(case['clock_alignment'])
        for rank in range(16):
            f=summary.parent/('case_00000/normal/clock_graph/dispatch/rank_%03d/clock_alignment.json'%rank)
            clock_ok(json.loads(f.read_text())['summary'])
            assert (f.parent/'replay_00.json').is_file()
        clock_evidence=case['clock_alignment']['acceptance']
    else:
        for rank in range(16):
            f=summary.parent/('case_00000/normal/combine/rank_%03d/clock_alignment.json'%rank)
            c=json.loads(f.read_text());meta=c['summary']
            model_api['validate_models'](meta['models'],16)
            assert meta['residual_validated'] is True and meta['interval_us']==10000
            assert meta['release_lateness_max_ns'] < 10000, 'Clock release late: measurement rejected'
            assert meta['release_skew_max_ns'] < 10000, 'Cross-rank release skew: measurement rejected'
            assert len(c['local_release_cycles'])==100 and all(x>0 for x in c['local_release_cycles'])
        clock_evidence={'mode':'stream','heldout_models_validated':True,'releases_per_rank':100,'interval_us':10000,'physical_all_core_wait_proof':False}
    counts={rank:[0,0] for rank in range(16)}
    for f in summary.parent.rglob('kernel_details.csv'):
        match=re.search(r'rank_(\d+)',str(f));assert match
        rank=int(match.group(1));assert rank in counts
        with f.open(encoding='utf-8-sig',newline='') as stream:
            for row in csv.DictReader(stream):
                row={k.replace(' ','').lower():v for k,v in row.items() if k}
                name=row.get('name',row.get('opname',''))
                if ('clock_wait_table' if OPERATION=='dispatch' else 'clock_sleep_at_kernel') in name:counts[rank][0]+=1
                if ('dispatch_jit' if OPERATION=='dispatch' else 'combine_put_jit') in name:counts[rank][1]+=1
    assert all(v==[100,100] for v in counts.values()),'Incomplete wait/Dispatch CSV records'
    errors=list(summary.parent.rglob('validation_*.error.json'));assert not errors
    tails=[v for rank in ranks for v in rank['kernel_us'][-50:]]
    assert len(tails)==800 and all(math.isfinite(v) and v>0 for v in tails)
    ordered=sorted(tails);at=799*.99;lo=int(at);p99=ordered[lo]+(ordered[lo+1]-ordered[lo])*(at-lo)
    stats={'mean_us':statistics.mean(tails),'p99_us':p99,'slowest_rank_mean_us':max(statistics.mean(r['kernel_us'][-50:]) for r in ranks)}
    assert abs(stats['mean_us']-perf['mean_kernel_us'])<1e-8
    if OPERATION=='dispatch':assert abs(p99-perf['p99_kernel_us'])<1e-8
    assert abs(stats['slowest_rank_mean_us']-perf['max_rank_mean_kernel_us'])<1e-8
    s.update(statistics=stats,tail_samples=800,csv_counts_by_rank=counts,clock_acceptance=clock_evidence,statistics_scope='800 pooled rank-tail kernel samples',st_statistics_scope=perf['summary_statistics_scope'],test_artifact_acceptance='PASS',contention='Fresh pre-idle only; no continuous contention proof')
    s.update(status='LATENCY_ARTIFACT_PASS',summary=str(summary),summary_sha256=sha(summary),rank_contracts=contracts,loaded_native_identity=True,jit_committed_entries=[str(p.relative_to(T)) for p in committed])
    idle=[]
    for i in range(16):
        p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(i)],capture_output=True,text=True,timeout=10)
        idle.append(p.returncode==0 and bool(re.search(r'NPU ID\s*:',p.stdout)) and not re.search(r'Process id\s*:\s*\d+',p.stdout,re.I))
    s['resource_release_status']='IDLE' if all(idle) else 'BUSY'

except Exception as exc:
    s.update(status='STOPPED',error=type(exc).__name__+': '+str(exc)[:400])
save();print(json.dumps(s,separators=(',',':')));sys.exit(0 if s['status']=='LATENCY_ARTIFACT_PASS' else 1)
