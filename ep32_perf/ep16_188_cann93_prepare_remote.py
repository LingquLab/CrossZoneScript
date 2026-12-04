import pathlib,json,subprocess,os,shlex,hashlib
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-6b254ec584c3-host188-cann93-v1');BASE=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5393d0d6fb83-host188-v1/source');SEED=pathlib.Path('/root/deepep-validation-6473-newpair-v1/source');REV='6b254ec584c375f4a2a475b924c6cb707241e16f'
assert not R.exists(),'Read existing receipt; no replay';R.mkdir()
s={'revision':REV,'root':str(R),'status':'PREPARING_CANN93','device_launch':False}
def git(p,*args):return subprocess.check_output(['git','-C',str(p),*args],text=True).strip()
def run(label,args):
 s['phase']=label;(R/'preparation.json').write_text(json.dumps(s,indent=2))
 p=subprocess.run(list(map(str,args)),capture_output=True,text=True,timeout=90);(R/(label+'.log')).write_text(p.stdout+p.stderr);assert p.returncode==0,label+' failed'
try:
 src=R/'source';run('clone',['git','clone','--no-hardlinks','--no-checkout',BASE,src]);run('checkout',['git','-C',src,'checkout','--detach',REV]);assert git(src,'rev-parse','HEAD')==REV
 deps=[]
 for name in ['deep_jit','fmt','shmem']:
  pin=git(src,'ls-tree','HEAD','third-party/'+name).split()[2];seed=SEED/'third-party'/name
  assert pathlib.Path(git(seed,'rev-parse','--show-toplevel'))==seed and git(seed,'rev-parse','HEAD')==pin
  assert not git(seed,'diff','HEAD','--name-only'),'Tracked dependency modifications'
  target=src/'third-party'/name;run('clone-'+name,['git','clone','--no-hardlinks','--no-checkout',seed,target]);run('checkout-'+name,['git','-C',target,'checkout','--detach',pin]);deps.append({'name':name,'revision':pin})
 sh=SEED/'third-party/shmem';inputs=[]
 for name in ['3rdparty','scripts/build.sh','CMakeLists.txt']:
  p=sh/name
  if p.is_dir():inputs.append({'path':str(p),'entries':[x.name for x in sorted(p.iterdir())[:20]]})
  elif p.is_file():
   lines=p.read_text(errors='replace').splitlines();hits=[]
   for i,x in enumerate(lines):
    if any(k in x for k in ['git clone','git submodule','download','3rdparty','nlohmann','json']):hits.extend(lines[max(0,i-1):i+2])
   inputs.append({'path':str(p),'dependency_context':list(dict.fromkeys(hits))[:35]})
 cann=pathlib.Path('/home/c00950756/CANN-9.3.0-B070/cann-9.3.0');s.update(status='CANN93_SOURCE_PREPARED',dependencies=deps,cann_root=str(cann),cann_version=(cann/'compiler/version.info').read_text()[:500],shmem_build_inputs=inputs,source_dirty=git(src,'status','--porcelain','--untracked-files=normal'))
except Exception as e:s.update(status='PREPARATION_FAILED_NO_DEVICE',error=type(e).__name__+': '+str(e)[:250])
(R/'preparation.json').write_text(json.dumps(s,indent=2));out={k:v for k,v in s.items() if k!='shmem_build_inputs'};out['shmem_build_inputs']=s.get('shmem_build_inputs',[])[:3]
for x in out['shmem_build_inputs']:
 if 'dependency_context' in x:x['dependency_context']=x['dependency_context'][:12]
t=json.dumps(out,separators=(',',':'));assert len(t.encode())<3700;print(t)
