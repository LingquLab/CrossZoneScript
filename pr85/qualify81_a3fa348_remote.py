import datetime,hashlib,json,os,pathlib,re,shlex,shutil,signal,socket,subprocess,sys,zipfile
B=pathlib.Path('/root/deepep-build-validation/pr85-dispatch-a3fa348-host81-v1')
old=B.parent/'pr85-dispatch-9d6e6e8-host81-v1/bs32-group4-v3'
prior=json.loads((old/'qualification-result.json').read_text())
assert prior['status']=='STOPPED' and prior['stage']=='bs32-group4-strict'
prior_log=(old/'bs32-group4-strict.log').read_text(errors='replace')
assert "unknown type name 'ReceiverDeviceIo'" in prior_log
T=B/'bs32-group4-v1';T.mkdir(exist_ok=False)
testdir=T/'runner/tests/elastic';testdir.mkdir(parents=True)
s={'revision':'a3fa3487fbcb76deb9c30cf704f9b2e7aae9f838','host':'90.90.93.81','root':str(T),'status':'PREPARING','device_test_launched':False,'protocol':'group4_v1','commands':[],'profiling':False,'predecessor_failure':{'root':str(old),'error':'Previous candidate JIT referenced renamed ReceiverDeviceIo; corrected in a3fa348','target_jit_cache_absent':True}}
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
        s['exception_messages']=[x[:450] for x in lines if re.search(r'^(?:FileNotFoundError|ModuleNotFoundError|RuntimeError|AssertionError|ValueError|ImportError):',x)][:4]
        raise RuntimeError(stage+' failed; no retry')
try:
    br=json.loads((B/'build-result.json').read_text());assert br['status']=='WHEEL_BUILT'
    wheel=pathlib.Path(br['wheel']);assert sha(wheel)==br['wheel_sha256']=='04448ccff0560dadb5da3cd035311057acbfce78a890a94578b5fbf3cba89b36'
    env=os.environ.copy()
    for k in ['PYTHONPATH','ASCEND_RT_VISIBLE_DEVICES','ASCEND_VISIBLE_DEVICES','CUDA_VISIBLE_DEVICES']:env.pop(k,None)
    env.update(PYTHONNOUSERSITE='1',TORCH_DEVICE_BACKEND_AUTOLOAD='0',DEEPEP_EP16_DISPATCH_PROTOCOL='group4_v1',DEEPEP_LL_BACKEND='rdma',EP_JIT_CACHE_DIR=str(T/'jit-cache'),DJ_DISABLE_CACHE_FALLBACK='1',DEEPEP_LL_RUN_REVISION=s['revision'],DEEPEP_LL_RUN_DIRTY='false')
    oldpy=br['build_python'];py=B/'runtime/bin/python'
    run('venv',[oldpy,'-m','venv','--system-site-packages',str(B/'runtime')],120,env)
    # Inherit dependencies, while the new wheel remains first on sys.path.
    oldsite=pathlib.Path(oldpy).parent.parent/'lib/python3.11/site-packages'
    site=B/'runtime/lib/python3.11/site-packages';(site/'pr85-dependencies.pth').write_text(str(oldsite)+chr(10))
    run('install',[str(py),'-m','pip','install','--no-index','--no-deps','--ignore-installed',str(wheel)],120,env)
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
    shutil.copyfile(B/'source/tests/elastic/test_ep_low_latency.py',testdir/'qualification_st.py')
    (testdir/'run_group4_bs32.py').write_text(TEST_WRAPPER)
    prefix='source '+shlex.quote(br['cann_root']+'/set_env.sh')+' >/dev/null\nexec '
    args=[str(py),str(testdir/'run_group4_bs32.py'),'--backend','rdma','--num-processes','16','--num-nodes','1','--num-tokens','32','--num-max-tokens-per-rank','32','--hidden','3584','--num-topk','8','--num-experts','384','--dtype','fp8','--fp8-scale-dtype','int32','--do-cpu-sync','0','--route','normal','--seed','1','--dispatch-only','--correctness-repeats','3','--skip-perf-test','--output-dir',str(T/'outputs'),'--run-name','bs32-strict','--group-backend','tcpstore']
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
    run('bs32-group4-strict',['bash','--noprofile','--norc','-c',prefix+shlex.join(args)],600,env,testdir)
    summary=T/'outputs/bs32-strict/summary.json';report=json.loads(summary.read_text())
    assert report['status']=='completed' and report['world_size']==16 and report['result_count']==1
    assert report['results'][0]['correctness']=='passed'
    contracts=[json.loads((summary.parent/('group4-contract-rank-%03d.json'%i)).read_text()) for i in range(16)]
    assert all(x['checks']>=4 and x['banks_reused'] for x in contracts)
    loaded=[json.loads((summary.parent/('loaded_rank_%03d.json'%i)).read_text()) for i in range(16)]
    expectedlibs={sha(package/'_C.cpython-311-x86_64-linux-gnu.so'),sha(package/'libdeepep_kernels.so'),sha(package/'.libs/libshmem.so'),sha(package/'.libs/aclshmem_bootstrap_config_store.so')}
    assert all(set(x['libraries'].values())==expectedlibs for x in loaded),'Loaded native identity mismatch'
    committed=list((T/'jit-cache').rglob('.committed'));assert committed,'Target JIT cache absent'
    s.update(status='DISPATCH_ARTIFACT_PASS',summary=str(summary),summary_sha256=sha(summary),rank_contracts=contracts,loaded_native_identity=True,jit_committed_entries=[str(p.relative_to(T)) for p in committed])
except Exception as exc:
    s.update(status='STOPPED',error=type(exc).__name__+': '+str(exc)[:400])
save();print(json.dumps(s,separators=(',',':')));sys.exit(0 if s['status']=='DISPATCH_ARTIFACT_PASS' else 1)
