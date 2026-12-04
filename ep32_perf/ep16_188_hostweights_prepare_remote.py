import pathlib,json,subprocess,hashlib,shutil,os,shlex
BASE=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5393d0d6fb83-host188-v1');R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-6b254ec584c3-host188-v1');REV='6b254ec584c375f4a2a475b924c6cb707241e16f';OLD='5393d0d6fb832bf8a6d0f5b67b925baeb809610c'
assert not R.exists(),'Read existing test-only preparation receipt before retry';old=json.loads((BASE/'dispatch-installed-state.json').read_text());assert old['status']=='STOPPED' and old['runs'][0]['post_idle'];R.mkdir();s={'revision':REV,'native_revision':OLD,'root':str(R),'status':'PREPARING','device_launch':False,'baseline_root':str(BASE)}
def save():(R/'preparation.json').write_text(json.dumps(s,indent=2))
def run(name,args,env=None):
 p=subprocess.run(list(map(str,args)),env=env,cwd=R,capture_output=True,text=True,timeout=120);(R/(name+'.stdout')).write_text(p.stdout);(R/(name+'.stderr')).write_text(p.stderr);assert p.returncode==0,name+' failed: '+p.stderr[-300:];return p.stdout
save()
try:
 assert hashlib.sha256(BUNDLE_BYTES).hexdigest()==BUNDLE_SHA;(R/'test-only.bundle').write_bytes(BUNDLE_BYTES);src=BASE/'source';run('fetch-test-only',['git','-C',src,'fetch',R/'test-only.bundle','HEAD']);assert run('rev',['git','-C',src,'rev-parse','FETCH_HEAD']).strip()==REV
 changes=run('change-scope',['git','-C',src,'diff','--name-only',OLD,REV]).splitlines();assert changes==['tests/elastic/test_ep_low_latency.py'];run('isolated-test-worktree',['git','-C',src,'worktree','add','--detach',R/'source',REV])
 build=json.loads((BASE/'build-result.json').read_text());runtime=json.loads((BASE/'runtime-installed-result.json').read_text());wheel=pathlib.Path(build['wheel']);assert hashlib.sha256(wheel.read_bytes()).hexdigest()==build['wheel_sha256']=='405351634d5e8f51d506172472ef583236bac16767e248d896fc2ea17b042de0'
 (R/'native-build-baseline.json').write_text(json.dumps(build,indent=2));build.update(revision=REV,native_revision=OLD,status='WHEEL_BUILT_INSTALLED_CPU_VERIFIED',python=runtime['python'],test_only_change=True);(R/'build-result.json').write_text(json.dumps(build,indent=2));(R/'runtime-installed-result.json').write_text(json.dumps(runtime,indent=2))
 for name in ['env_list.json','check_npu_status.py']:shutil.copy2(BASE/name,R/name)
 (R/'prompt-jit-cache/packages').mkdir(parents=True);envtext=(BASE/'environment-installed.sh').read_text();envtext+='\nexport EP_JIT_CACHE_DIR='+shlex.quote(str(R/'prompt-jit-cache/packages'))+'\nexport DEEPEP_LL_RUN_REVISION='+REV+'\nexport DEEPEP_LL_RUN_DIRTY=0\n';(R/'environment-installed.sh').write_text(envtext)
 raw=subprocess.check_output(['bash','--noprofile','--norc','-c','source '+shlex.quote(str(R/'environment-installed.sh'))+' >/dev/null\nenv -0']);env=dict(x.split('=',1) for x in raw.decode().split('\0') if '=' in x)
 check="import torch,json,struct,sys;rows=[]\nfor b in [32,64,128]:\n x=(torch.arange(1,9,dtype=torch.float32)/32).repeat(b,1).contiguous();oracle=torch.tensor([[k/32 for k in range(1,9)]]*b,dtype=torch.float32);assert torch.equal(x,oracle) and x.dtype==torch.float32 and list(x.shape)==[b,8] and x.is_contiguous() and x.stride()==(8,1);assert x.numpy().tobytes()==b''.join(struct.pack('<f',k/32) for _ in range(b) for k in range(1,9));rows.append({'B':b,'dtype':str(x.dtype),'shape':list(x.shape),'stride':list(x.stride()),'exact_formula_bytes':True})\nprint(json.dumps({'CPU_weights':rows,'H2D_exact_check':'required in each patched test before timing/capture','NPU_initialized':torch.npu.is_initialized()}))"
 out=run('cpu-weight-formula',[runtime['python'],'-c',check],env);cpu=json.loads(out.splitlines()[-1]);assert not cpu['NPU_initialized']
 s.update(status='TEST_ONLY_PREPARED_CPU_EXACT',wheel_sha256=build['wheel_sha256'],python=runtime['python'],cpu_verification=cpu,source_dirty=False,fresh_JIT_empty=not any((R/'prompt-jit-cache/packages').iterdir()));save()
except Exception as ex:s.update(status='STOPPED',error=type(ex).__name__+': '+str(ex)[:450]);save()
print(json.dumps(s,separators=(',',':')))
if s['status']=='STOPPED':raise SystemExit(1)
