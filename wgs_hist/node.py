"""Build in a new directory or run just the idle-gated single-card WGS job."""
from pathlib import Path
import os,sys,subprocess,hashlib,shutil,json,time,socket
job='ma-job-4f641ec7-305a-4eee-9f78-2b663351d044'
assert any(job in v for k,v in os.environ.items() if 'JOB' in k)
out=Path(__file__).resolve().parent
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def send(x):
    print('__WGS__'+json.dumps(x),flush=True)
def save(x,name='state'):
    (out/(name+'.json')).write_text(json.dumps(x,indent=2))
def describe(dev,topic):
    r=subprocess.run(['npu-smi','info','-t',topic,'-i',str(dev)],capture_output=True,text=True,timeout=20)
    (out/(topic+'.log')).write_text(r.stdout+r.stderr)
    return dict(exit=r.returncode,lines=[s.strip() for s in r.stdout.splitlines() if any(k in s.lower() for k in ('product name','chip name','npu name','health','warning','alarm','fault'))][:12])
if sys.argv[1]=='build':
    import tarfile
    revision='2b900a3e726f60ac988fd75095d6c1ad741ce64e'
    archive=out/'source-2b900a3.tar.gz'
    assert sha(archive)=='034aa6f0ad193d0b7d5857e395e5f7857ec220fd598523141c536265d9e27193'
    src=out/'src'
    with tarfile.open(archive,'r:gz') as t:
        assert t.pax_headers.get('comment')==revision
        for m in t:
            assert not m.name.startswith('/') and '..' not in Path(m.name).parts and (m.isfile() or m.isdir())
            if m.isfile():
                dst=src/m.name
                dst.parent.mkdir(parents=True,exist_ok=True)
                dst.write_bytes(t.extractfile(m).read())
    headers=src/'deep_gemm/include'
    files=sorted(p for p in headers.rglob('*') if p.is_file())
    digest=hashlib.sha256()
    for p in files:digest.update(p.relative_to(headers).as_posix().encode()+b'\0'+p.read_bytes())
    assert len(files)==79 and digest.hexdigest()=='ae73a01aa6d583bb1eaeb63dc365d2e491861aecbd2d63cfcced7f796dfc2862'
    local=Path('/tmp/tilexr')/out.parents[2].name/job/out.name/'build'
    local.mkdir(parents=True,exist_ok=False)
    for name in ('generate.py','build.sh','bridge.cpp','check.hpp'):shutil.copyfile(out/name,local/name)
    with (out/'build.log').open('wb') as log:
        rc=subprocess.run(['bash','build.sh',str(src)],cwd=local,stdout=log,stderr=subprocess.STDOUT,timeout=360).returncode
    if rc:
        send(dict(status='FAIL',stage='offline-build',rc=rc,errors=[s[:280] for s in (out/'build.log').read_text(errors='replace').splitlines() if 'error:' in s.lower()][:4]));sys.exit(1)
    assert sha(local/'fixture.hpp')=='3f9be66b99eae97245f7b60e451c9376abfe22a3a913621119f47c3573827bdc'
    for name in ('fixture.hpp','base.hpp','single.o','split.o','cache.o','cursor.o','ahead.o','bridge0.so','bridge1.so'):shutil.copyfile(local/name,out/name)
    version=Path('/usr/local/Ascend/cann-9.2.2/compiler/version.info').read_text().splitlines()[0]
    shutil.copytree(local/'overlay',out/'overlay')
    x=dict(overlay_sha256={p.relative_to(local).as_posix():sha(p) for p in (local/'overlay').rglob('*.hpp')},status='PASS',revision=revision,toolkit=version,headers_sha256=digest.hexdigest(),source_sha256=sha(src/'tests/megamoe_pooled/wgs_stage2_npu.asc'),files_sha256={s:sha(out/s) for s in ('generate.py','bridge.cpp','check.hpp','build.sh','fixture.hpp','base.hpp','single.o','split.o','cache.o','cursor.o','ahead.o','bridge0.so','bridge1.so','capture.py','analyze.py','node.py')})
    save(x,'build');send(x);sys.exit()
assert sys.argv[1]=='run'
dev,worker=map(int,sys.argv[2:4])
build=json.loads((out/'build.json').read_text())
for n,h in build['files_sha256'].items():assert sha(out/n)==h
label=sys.argv[4]
assert label in ('single1','split1','cache1','cursor1','ahead1','ahead2','cursor2','cache2','split2')
mode=label[:-1]
local=Path('/tmp/tilexr')/out.parents[2].name/job/out.name/label
base=out
out=base/label
out.mkdir(exist_ok=False)
local.mkdir(parents=True,exist_ok=False)
for n in (mode+'.o','bridge1.so' if mode=='single' else 'bridge0.so','capture.py','analyze.py'):
    shutil.copyfile(base/n,local/n);assert sha(local/n)==build['files_sha256'][n]
state=dict(variant=mode,worker=worker,device=dev,host=socket.gethostname(),board=describe(dev,'board'),health=describe(dev,'health'),started=False)
probe=subprocess.run([sys.executable,'-c',(base/'gate.py').read_text()],capture_output=True,text=True,timeout=50)
(out/'final-gate.log').write_text(probe.stdout+probe.stderr)
checks=[json.loads(s.split('__CLOCK_NODE__',1)[1]) for s in probe.stdout.splitlines() if '__CLOCK_NODE__' in s]
if probe.returncode or len(checks)!=1 or dev not in checks[0]['idle'] or dev in checks[0]['busy']+checks[0]['indeterminate']:
    state.update(status='NO_LAUNCH');save(state);send(state);sys.exit(1)
state.update(status='RUNNING',idle_at_launch=True,utc=time.time())
with (out/'launch.json').open('x') as file:json.dump(state,file)
with (out/'capture.stdout').open('wb') as stdout,(out/'capture.stderr').open('wb') as stderr:
    proc=subprocess.Popen([sys.executable,'capture.py',str(dev),mode],cwd=local,stdout=stdout,stderr=stderr,start_new_session=True)
    state.update(started=True,pid=proc.pid);save(state)
    rc=proc.wait()
def own():
    p=subprocess.run(['ps','-eo','pid=,pgid='],text=True,capture_output=True,timeout=10,check=True)
    return [l.split()[0] for l in p.stdout.splitlines() if len(l.split())==2 and l.split()[1]==str(proc.pid)]
for _ in range(25):
    if not own():break
    time.sleep(1)
state.update(exit_code=rc,own_exited=not own(),checked_utc=time.time(),status='FAIL')
if state['own_exited'] and rc:state['retry_not_before']=state['checked_utc']+100
save(state)
for n in ('metadata.json','result.json','kernel-samples.csv','profiler'):
    p=local/n
    if p.is_dir():shutil.copytree(p,out/n)
    elif p.is_file():shutil.copyfile(p,out/n)
state['validation']=[s for s in (out/'capture.stdout').read_text(errors='replace').splitlines() if s.startswith('VERIFY ')][:3]
if rc==0 and state['own_exited']:
    result=json.loads((out/'result.json').read_text())
    assert result['status']=='PASS' and len(state['validation'])==3
    assert sha(out/result['raw_file'])==result['raw_sha256'] and sha(out/'kernel-samples.csv')==result['sample_sha256']
    hashes={label:sha(local/(label+'.bin')) for label in ('epoch1','epoch2','capture30')}
    assert len(set(hashes.values()))==3
    state.update(status='PASS',result=result,z_hashes=hashes,validated_jobs_per_call=96 if mode!='single' else None,activation_tiles=432,free_generation=2 if mode=='single' else 4)
else:
    state['errors']=[s[:220] for s in (out/'capture.stderr').read_text(errors='replace').splitlines() if 'Error:' in s or s.startswith(('FAIL at','ACL error'))][-5:]
save(state);send(state)
sys.exit(0 if state['status']=='PASS' else 1)
