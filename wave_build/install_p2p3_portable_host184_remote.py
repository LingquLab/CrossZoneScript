"""Receive and install two matching wheels in private venvs; no NPU launch."""
import hashlib,json,platform,shlex,subprocess,sys,tarfile
from pathlib import Path
root=Path(ROOT);assert platform.machine()=='x86_64' and not root.exists()
root.mkdir(parents=True);state=dict(status='PREPARING',host='90.90.93.184',bs=256,device_launch=False,native_rebuilt=False,checks=[],provenance={})
def save():(root/'prepare-receipt.json').write_text(json.dumps(state,indent=2))
save()
archive=root/'portable.tar.gz'
with archive.open('wb') as f:
 total=0
 while True:
  data=sys.stdin.buffer.read(1024*1024)
  if not data:break
  total+=len(data);assert total<=512*1024*1024;f.write(data)
assert total==ARCHIVE_BYTES and hashlib.sha256(archive.read_bytes()).hexdigest()==ARCHIVE_SHA
with tarfile.open(archive,'r:gz') as t:
 members=t.getmembers();assert sum(x.size for x in members)<=2*1024*1024*1024
 for m in members:
  dest=(root/m.name).resolve();assert dest.is_relative_to(root) and m.isfile()
  dest.parent.mkdir(parents=True,exist_ok=True)
  with t.extractfile(m) as source,dest.open('wb') as target:
   while True:
    data=source.read(1024*1024)
    if not data:break
    target.write(data)
manifest=json.loads((root/'manifest.json').read_text());assert manifest['clock_protocol']==2
cann=Path('/usr/local/Ascend/cann-9.3.0');py='/root/miniforge3/envs/py311_luya/bin/python'
assert (cann/'set_env.sh').is_file()
compiler=cann/'tools/bisheng_compiler/bin/bisheng'
assert compiler.is_file();compiler_sha=hashlib.sha256(compiler.read_bytes()).hexdigest()
prefix='set -e\nsource '+shlex.quote(str(cann/'set_env.sh'))+' >/dev/null 2>&1\nexport TORCH_DEVICE_BACKEND_AUTOLOAD=0\n'
def run(label,args,configured=False,timeout=180):
 state['phase']=label;save()
 if configured:args=['bash','--noprofile','--norc','-c',prefix+shlex.join([str(x) for x in args])]
 q=subprocess.run([str(x) for x in args],capture_output=True,text=True,timeout=timeout,cwd=root)
 (root/(label+'.stdout.log')).write_text(q.stdout);(root/(label+'.stderr.log')).write_text(q.stderr)
 state['checks'].append(dict(phase=label,exit_code=q.returncode));save()
 assert q.returncode==0,label+' failed; inspect saved logs'
 return q.stdout
for file,digest in manifest['harness_sha256'].items():assert hashlib.sha256((root/'harness/tests'/file).read_bytes()).hexdigest()==digest
try:
 sites=json.loads(run('donor-sites',[py,'-c','import site,json;print(json.dumps(site.getsitepackages()))']))
 for label,p in manifest['runtimes'].items():
  assert p['device_compiler_sha256']==compiler_sha,'CANN compiler differs from source wheel'
  wheel=root/p['wheel'];assert hashlib.sha256(wheel.read_bytes()).hexdigest()==p['wheel_sha256']
  variant=root/label;variant.mkdir();runtime=variant/'wave-runtime';rp=runtime/'bin/python'
  run(label+'-venv',[py,'-m','venv','--system-site-packages',runtime])
  site=Path(run(label+'-site',[rp,'-c','import sysconfig;print(sysconfig.get_path("purelib"))']).strip())
  (site/'donor-dependencies.pth').write_text('\n'.join(sites)+'\n')
  run(label+'-install',[rp,'-m','pip','install','--no-index','--no-deps','--ignore-installed',wheel],True)
  probe='import hashlib,json,sysconfig,torch,torch_npu,deep_ep;from pathlib import Path;from deep_ep._native import require_native;from deep_ep import ep16_wave_plan;n=require_native("portable P2/P3");library=Path(n.shmem_library_path()).resolve();assert n.low_latency_clock_alignment_version==2;assert not torch.npu.is_initialized();assert Path(deep_ep.__file__).resolve().parent==Path(sysconfig.get_path("purelib"))/"deep_ep";print(json.dumps(dict(torch=str(torch.__version__),torch_npu=str(torch_npu.__version__),torch_cxx11_abi=bool(torch._C._GLIBCXX_USE_CXX11_ABI),plan_abi=ep16_wave_plan._ABI,shmem_library_path=str(library),sdk_sha256=hashlib.sha256(library.read_bytes()).hexdigest())))'
  native=json.loads(run(label+'-cpu-import',[rp,'-c',probe],True,90))
  for key in ['torch','torch_npu','torch_cxx11_abi']:assert native[key]==p['framework'][key],key+' differs from wheel build'
  assert native['plan_abi']==p['plan_abi'] and native['sdk_sha256']==p['sdk_sha256']
  state['provenance'][label]=dict(revision=p['revision'],wheel_sha256=p['wheel_sha256'],device_compiler_sha256=compiler_sha,native=native)
  config=dict(host='90.90.93.184',root=str(variant),bs=256,cann=str(cann),python=py)
  (variant/'config.json').write_text(json.dumps(config,indent=2))
  prepared=dict(status='PREPARED',root=str(variant),host=config['host'],bs=256,revision=p['revision'],plan_abi=p['plan_abi'],clock_protocol=2,device_launch=False,native_rebuilt=False,harness=str(root/'harness/tests/ubx/test_combine.py'),runtimes=dict(wave=dict(python=str(rp),revision=p['revision'],wheel_sha256=p['wheel_sha256'],sdk_lib_sha256=p['sdk_sha256'])))
  (variant/'prepare-receipt.json').write_text(json.dumps(prepared,indent=2))
  # Diagnostic patch is identical to the .81 A/B; it changes no acceptance gate.
  exec(DIAGNOSTICS,dict(root=variant,p=prepared))
 state['status']='PREPARED'
except Exception as exc:state.update(status='FAIL',error_type=type(exc).__name__)
save();text=json.dumps(state,separators=(',',':'));assert len(text.encode())<=4096
print(text);raise SystemExit(0 if state['status']=='PREPARED' else 1)
