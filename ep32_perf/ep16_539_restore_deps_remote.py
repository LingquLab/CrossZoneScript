import pathlib,subprocess,json,hashlib,shutil
R=pathlib.Path('/root/deepep-build-validation/ep16-2x8p-5393d0d6fb83-v1');S=R/'source';seed=pathlib.Path('/root/deepep-build-validation/baseline807-host81-6473-v1/source');s=json.loads((R/'build-result.json').read_text());assert s['revision']=='5393d0d6fb832bf8a6d0f5b67b925baeb809610c' and s['status']=='BUILD_FAILED_NO_DEVICE' and s['phase']=='native-wheel' and not s['device_launch'];assert not list((R/'wheels').glob('*.whl'))
def git(p,*a):return subprocess.check_output(['git','-C',str(p),*a],text=True).strip()
assert git(S,'rev-parse','HEAD')==s['revision'] and not git(S,'diff','HEAD','--name-only')
D=R/'missing-deepjit-first-failure';D.mkdir(exist_ok=False);shutil.copy2(R/'build-result.json',D/'build-result.json');shutil.copy2(R/'native-wheel.log',D/'native-wheel.log');rows=[]
for name,pin,header in [('deep_jit','65f513952b8771408a19202f65e36398522db6db','include/deep_jit'),('fmt','40626af88bd7df9a5fb80be7b25ac85b122d6c21','include/fmt/format.h')]:
 src=seed/'third-party'/name;dest=S/'third-party'/name;assert git(src,'rev-parse','--show-toplevel')==str(src) and git(src,'rev-parse','HEAD')==pin and not git(src,'status','--porcelain','--untracked-files=normal')
 assert git(S,'ls-tree','HEAD','third-party/'+name).split()[2]==pin and (not dest.exists() or not any(dest.iterdir()))
 with (D/(name+'-restore.log')).open('wb') as f:
  p=subprocess.run(['git','clone','--no-hardlinks','--no-checkout',str(src),str(dest)],stdout=f,stderr=subprocess.STDOUT,timeout=90);assert p.returncode==0,name+' clone failed'
  p=subprocess.run(['git','-C',str(dest),'checkout','--detach',pin],stdout=f,stderr=subprocess.STDOUT,timeout=60);assert p.returncode==0,name+' checkout failed'
 assert git(dest,'rev-parse','HEAD')==pin and not git(dest,'status','--porcelain','--untracked-files=normal') and (dest/header).exists()
 rows.append({'dependency':name,'revision':pin,'source':str(src),'destination':str(dest),'clean':True})
SDK=seed/'third-party/shmem/install/shmem';mf=json.loads((SDK/'deepep-sdk.json').read_text());assert mf['revision']=='b41a8fa560b03ddfd9001052cd6002c6a28de809'
for name,h in mf['sha256'].items():assert hashlib.sha256((SDK/name).read_bytes()).hexdigest()==h,'SDKhash '+name
assert not git(S,'status','--porcelain','--untracked-files=normal')
p=subprocess.run(['npu-smi','info','-m'],capture_output=True,text=True,timeout=30);(R/'npu-mapping.stdout').write_text(p.stdout);(R/'npu-mapping.stderr').write_text(p.stderr)
o={'status':'LOCKED_DEPENDENCIES_RESTORED','revision':s['revision'],'dependencies':rows,'external_shmem_revision':mf['revision'],'external_shmem_hashes_verified':True,'main_checkout_dirty':False,'CMake_checks_unchanged':True,'mapping_exit':p.returncode,'device_mapping':p.stdout[:2100],'build_pass':False,'BS32':'NOT_STARTED','BS64':'NOT_STARTED','BS128':'NOT_STARTED','no_kernel_launch':True};(R/'dependency-restoration.json').write_text(json.dumps(o,indent=2));t=json.dumps(o,separators=(',',':'));assert len(t.encode())<3950;print(t)
