"""Receive shared sources/SDK plus isolated pytest files; preserve old runtimes."""
import hashlib,json,shlex,subprocess,sys,tarfile
from pathlib import Path
root=Path(ROOT);assert not root.exists();root.mkdir(parents=True)
for name in ['sources','testdeps']:
 archive=root/(name+'.tar.gz')
 # The two archives arrive with a fixed length prefix supplied by the launcher.
 remaining=ARCHIVES[name]['bytes'];digest=hashlib.sha256()
 with archive.open('wb') as f:
  while remaining:
   data=sys.stdin.buffer.read(min(1024*1024,remaining));assert data;remaining-=len(data);digest.update(data);f.write(data)
 assert digest.hexdigest()==ARCHIVES[name]['sha256']
 with tarfile.open(archive,'r:gz') as t:
  members=t.getmembers();assert sum(m.size for m in members)<=5*1024*1024*1024
  for m in members:
   target=(root/m.name).resolve();assert target.is_relative_to(root)
   if m.isdir():target.mkdir(parents=True,exist_ok=True);continue
   assert m.isfile();target.parent.mkdir(parents=True,exist_ok=True)
   with t.extractfile(m) as source,target.open('wb') as dest:
    while True:
     data=source.read(1024*1024)
     if not data:break
     dest.write(data)
   target.chmod(m.mode&0o777)
assert not sys.stdin.buffer.read(1),'Unexpected archive bytes'
sdk=root/'sdk';assert hashlib.sha256((sdk/'lib/libshmem.so').read_bytes()).hexdigest()=='8c703e123bf3981836ee067d598a0957acca8a8d00e8ef7ef8783f08b5516cb8'
legacy=Path('/root/deepep-build-validation/ep16-five-bench-f2d2240-host188-bs512-v1')
old=json.loads((legacy/'prepare-receipt.json').read_text());assert old['status']=='PREPARED' and old['runtimes']['baseline']['revision']=='a58af67c438e689ee9de3e3348a3c2e519513834'
oldpy=old['runtimes']['baseline']['python'];cann=Path('/usr/local/Ascend/cann-9.2.T101');assert (cann/'lib64/libc_sec.so').is_file()
prefix='set -e\nsource '+shlex.quote(str(cann/'set_env.sh'))+' >/dev/null 2>&1\nexport TORCH_DEVICE_BACKEND_AUTOLOAD=0\n'
def run(label,args,configured=False):
 if configured:args=['bash','--noprofile','--norc','-c',prefix+shlex.join([str(x) for x in args])]
 q=subprocess.run([str(x) for x in args],capture_output=True,text=True,timeout=90,cwd=root)
 (root/(label+'.stdout.log')).write_text(q.stdout);(root/(label+'.stderr.log')).write_text(q.stderr)
 assert q.returncode==0,label+' failed; inspect saved logs'
 return q.stdout
probe='import json,sys,torch,torch_npu,pybind11;assert not torch.npu.is_initialized();print(json.dumps(dict(paths=[p for p in sys.path if p],torch=str(torch.__version__),torch_npu=str(torch_npu.__version__))))'
donor=json.loads(run('historical-framework',[oldpy,'-c',probe],True))
buildenv=root/'build-runtime';run('build-venv',[oldpy,'-m','venv','--system-site-packages',buildenv]);py=buildenv/'bin/python'
site=Path(run('build-site',[py,'-c','import sysconfig;print(sysconfig.get_path("purelib"))']).strip())
(site/'gate0-dependencies.pth').write_text(str(root/'pytest-deps')+'\n'+'\n'.join(donor['paths'])+'\n')
probe='import json,torch,torch_npu,pytest,pybind11;assert not torch.npu.is_initialized();print(json.dumps(dict(torch=str(torch.__version__),torch_npu=str(torch_npu.__version__),pytest=pytest.__version__)))'
actual=json.loads(run('private-framework',[py,'-c',probe],True))
assert all(actual[k]==donor[k] for k in ['torch','torch_npu'])
manifest=json.loads((root/'source-manifest.json').read_text())
for label,prior in [('baseline',old),('p3',manifest['runtimes']['p3'])]:
 directory=root/'donor'/label;directory.mkdir(parents=True)
 prior.update(root=str(directory),host='90.90.93.188',sdk=str(sdk))
 if label=='p3':prior['runtimes']['wave']['source']=str(root/'sources/p3')
 prior['runtimes']['wave']['python']=str(py)
 (directory/'prepare-receipt.json').write_text(json.dumps(prior,indent=2))
 cfg=dict(root=str(directory),host='90.90.93.188',bs=256,cann=str(cann),python=str(py),sdk=str(sdk))
 (directory/'config.json').write_text(json.dumps(cfg,indent=2))
state=dict(status='PREPARED',device_launch=False,host='90.90.93.188',framework=actual,sdk_sha256=hashlib.sha256((sdk/'lib/libshmem.so').read_bytes()).hexdigest())
(root/'source-prepare-receipt.json').write_text(json.dumps(state,indent=2));print(json.dumps(state,separators=(',',':')))
