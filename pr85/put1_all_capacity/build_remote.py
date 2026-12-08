"""Isolated OFF build; fresh occupancy gate and immutable source payload."""
import datetime,hashlib,io,json,os,pathlib,re,shlex,subprocess,sys,tarfile,zipfile
ROOT=pathlib.Path('/root/deepep-build-validation/pr85-put1-6de3341-host188-v1')
OLD=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-f134d22173c6-host188-frozenA-v1')
CANN=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0')
REV='6de334175db1bdb15f06d488156cd8e9db2f7455'
state={'revision':REV,'host':'90.90.93.188','root':str(ROOT),'status':'PREPARING','device_test_launched':False,'reference_profile':False,'commands':[]}
def within(path, root):
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False

def digest(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def save(): (ROOT/'build-result.json').write_text(json.dumps(state,indent=2))
def command(stage,args,timeout,cwd=None,env=None):
    state['stage']=stage;save()
    with (ROOT/(stage+'.log')).open('wb') as log:
        try: p=subprocess.run(args,cwd=cwd,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=timeout); rc=p.returncode
        except subprocess.TimeoutExpired: rc=124
    state['commands'].append({'stage':stage,'exit':rc});save()
    if rc:
        lines=(ROOT/(stage+'.log')).read_text(errors='replace').splitlines()
        errors=[i for i,x in enumerate(lines) if re.search(r'error:|Error|FAILED|RuntimeError|AssertionError',x)]
        i=errors[0] if errors else max(0,len(lines)-4)
        state['first_error']=[x[:350] for x in lines[i:i+5]]
        raise RuntimeError(stage+' failed; no automatic retry')
try:
    ROOT.mkdir(parents=True,exist_ok=False);save()
    devices=[]
    for i in range(16):
        p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(i)],capture_output=True,text=True,timeout=12)
        devices.append({'device':i,'exit':p.returncode,'idle':p.returncode==0 and bool(re.search(r'NPU ID\s*:',p.stdout)) and not re.search(r'Process id\s*:\s*\d+',p.stdout,re.I)})
    state['pre_occupancy']=devices;save()
    assert all(x['idle'] for x in devices),'Fresh16idle not established; no build'
    payload=sys.stdin.buffer.read(); assert hashlib.sha256(payload).hexdigest()==PAYLOAD_SHA
    def extract(data,target):
        target.mkdir(parents=True,exist_ok=True)
        with tarfile.open(fileobj=io.BytesIO(data),mode='r:gz') as tf:
            for m in tf.getmembers():
                q=pathlib.PurePosixPath(m.name)
                assert not q.is_absolute() and '..' not in q.parts
                assert not m.islnk()
                if m.issym(): assert within((target/m.name).parent.joinpath(m.linkname).resolve(), target.resolve())
            tf.extractall(target)
    extract(payload,ROOT/'payload')
    manifest=json.loads((ROOT/'payload/manifest.json').read_text())
    assert manifest['revision']==REV
    for name,expected in manifest['sha256'].items(): assert digest(ROOT/'payload'/name)==expected
    source=ROOT/'source';extract((ROOT/'payload/source.tar.gz').read_bytes(),source)
    for name,archive in [('deep_jit','deepjit.tar.gz'),('fmt','fmt.tar.gz')]:extract((ROOT/'payload'/archive).read_bytes(),source/'third-party'/name)
    old_receipt=json.loads((OLD/'build-result.json').read_text());oldpy=pathlib.Path(old_receipt['python']);assert oldpy.is_file()
    assert old_receipt['status']=='WHEEL_BUILT_INSTALLED_CPU_VERIFIED'
    assert old_receipt['cann_root']==str(CANN)
    version=(CANN/'compiler/version.info').read_text()
    assert 'Version=9.3.0' in version and (CANN/'set_env.sh').is_file()
    sdk=pathlib.Path(old_receipt['SHMEM_ROOT'])
    assert str(sdk)=='/root/deepep-build-validation/frozen-A-sdk-host188-v1/shmem'
    sm=sdk/'deepep-sdk.json'
    assert digest(sm)==old_receipt['sdk_manifest_sha256']=='5cd9d5fd6b8345d4464a2590c3ea829840d7f7ec28b633a52365d12978d5bcfb'
    identity=json.loads(sm.read_text())
    state['cann_compiler_version']=version
    assert identity['build']['target']=='Ascend950' and identity['build']['rdma_backend']=='HNS_1825'
    for rel,expected in identity['sha256'].items():
        p=(sdk/rel).resolve();assert within(p, sdk.resolve()) and digest(p)==expected,'SDK identity mismatch: '+rel
    state.update(cann_root=str(CANN),SHMEM_ROOT=str(sdk),sdk_manifest_sha256=digest(sm),sdk_build=identity['build'],dependency_revisions=manifest['dependencies'],source_archive_sha256=manifest['sha256']['source.tar.gz'])
    env=os.environ.copy();env.update(PYTHONNOUSERSITE='1',TORCH_DEVICE_BACKEND_AUTOLOAD='0',ASCEND_HOME_PATH=str(CANN),SHMEM_ROOT=str(sdk),DEEPEP_NPU_ARCH='Ascend950',DEEPEP_LL_REFERENCE_PROFILE='OFF',DEEPEP_BUILD_MEGAMOE='OFF',DEEPEP_BUILD_EP_GMM_FUSED='OFF',CMAKE_BUILD_PARALLEL_LEVEL='4')
    prefix='source '+shlex.quote(str(CANN/'set_env.sh'))+' >/dev/null\nexec '
    command('wheel',['bash','--noprofile','--norc','-c',prefix+shlex.join([str(oldpy),'-m','pip','wheel','--no-deps','--no-build-isolation','--no-index','--wheel-dir',str(ROOT/'wheels'),'.'])],1500,source,env)
    wheels=list((ROOT/'wheels').glob('*.whl'));assert len(wheels)==1;wheel=wheels[0]
    with zipfile.ZipFile(wheel) as z:
        mismatches=[];n=0
        for p in (source/'deep_ep/include').rglob('*'):
            if p.is_file() and p.suffix in {'.h','.hpp'}:
                rel=p.relative_to(source).as_posix(); n+=1
                if rel not in z.namelist() or hashlib.sha256(z.read(rel)).hexdigest()!=digest(p):mismatches.append(rel)
        assert not mismatches,'Wheel source identity mismatch: '+str(mismatches[:4])
    state.update(status='WHEEL_BUILT',wheel=str(wheel),wheel_sha256=digest(wheel),verified_header_files=n,build_python=str(oldpy))
    save()
except Exception as exc:
    state.update(status='STOPPED',error=type(exc).__name__+': '+str(exc)[:350])
    if ROOT.exists():save()
print(json.dumps(state,separators=(',',':')))
if state['status']!='WHEEL_BUILT': sys.exit(1)
REVISION=REV
TEST_WRAPPER=(ROOT/'payload/run_put1.py').read_text()
for BATCH,CAPACITY in [(32,32),(32,256),(1,1)]:
    try:
        exec(compile((ROOT/'payload/qualify.py').read_text(),str(ROOT/'payload/qualify.py'),'exec'))
    except SystemExit as outcome:
        if outcome.code: raise

a=[]
for cap in [32,256]:
    folder=ROOT/('BS32-M'+str(cap))/'outputs/put1-e2e'
    a.append([json.loads((folder/('put1-contract-rank-%03d.json'%r)).read_text()) for r in range(16)])
for x,y in zip(*a):
    for key in ['route_sha256','task_sha256','source_sha256','type_counts']:
        assert x[key]==y[key], 'Capacity changed '+key
assert sum(x['type_counts'][1] for x in a[0])>0, 'No remote multi-slot reduction coverage'
small=[json.loads((ROOT/'BS1-M1/outputs/put1-e2e'/('put1-contract-rank-%03d.json'%r)).read_text()) for r in range(16)]
assert sum(x['type_counts'][1] for x in small)>0
print(json.dumps({'capacity_task_equivalence':'PASS','BS32_capacities':[32,256],'remote_multi_slot_covered':True,'BS1_capacity1':'PASS'}))
