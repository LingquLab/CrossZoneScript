"""Compile exact P2 headers against the retained successful BS512 JIT source."""
import base64, hashlib, io, json, pathlib, shlex, subprocess, sys, tarfile
root=pathlib.Path('/root/deepep-build-validation/ep16-compare-a2c66dc-755a14e5-host184-v1')
work=root/'p2-stage-submit-v1'
work.mkdir(exist_ok=False)
source=work/'source'; source.mkdir()
build=work/'build'; build.mkdir()
r={'status':'PREPARING','device_launch':False,'revision':revision,
   'archive_sha256':hashlib.sha256(base64.b64decode(archive)).hexdigest()}
try:
 with tarfile.open(fileobj=io.BytesIO(base64.b64decode(archive))) as bundle:
  for member in bundle.getmembers():
   p=pathlib.PurePosixPath(member.name)
   assert not p.is_absolute() and '..' not in p.parts and (member.isfile() or member.isdir())
  bundle.extractall(source)
 r['header_sha256']={}
 for relative,expected in {
  'impls/ep/dispatch_ep16.hpp':'acd42fce60f1483f01fad30fb42bbdc1770a23358609c9b3bc5695267fe8e3cb',
  'layout/ep/ep16_hybrid.hpp':'4f877583484263f8b24eeb253b2298c8a3fd76199152c8b26ae8604175ee4ef8'}.items():
  actual=hashlib.sha256((source/'deep_ep/include/deep_ep'/relative).read_bytes()).hexdigest()
  assert actual==expected
  r['header_sha256'][relative]=actual
 cfg=json.loads((root/'prepare-receipt.json').read_text()); assert cfg['status']=='PREPARED'
 cache=root/'p0-source-sync512-v1/candidate-jit-cache/cache'
 metas=sorted(p for p in cache.glob('dispatch.*/meta.json') if (p.parent/'.committed').exists())
 assert len(metas)==1, 'Expected one passing P0 BS512 dispatch metadata'
 meta=metas[0]; data=json.loads(meta.read_text())
 flags=data['compiler_options']['extra_bisheng_flags']
 assert '-DDEEPEP_EP16_DISPATCH=1' in flags and '-DDEEPEP_LL_RDMA=1' in flags
 (build/'kernel.asc').write_bytes((meta.parent/'kernel.asc').read_bytes())
 parts=shlex.split(data['command']); boundary=parts.index('&&')
 comp,link=parts[:boundary],parts[boundary+1:]
 assert '&&' not in link and not any(x in parts for x in [';','|','||'])
 oldsource=[x for x in comp if x.endswith('kernel.asc')]; assert len(oldsource)==1
 comp[comp.index(oldsource[0])]=str(build/'kernel.asc')
 oldobj=comp[comp.index('-o')+1]; comp[comp.index('-o')+1]=str(build/'kernel.rel.o')
 comp[1:1]=['-I'+str(source/'deep_ep/include')]
 link[link.index(oldobj)]=str(build/'kernel.rel.o');link[link.index('-o')+1]=str(build/'kernel.o')
 r.update(cann=cfg['cann'],sdk=cfg['sdk'],metadata=str(meta),builds={})
 for label,argv in [('device',comp),('link',link)]:
  (build/(label+'-argv.json')).write_text(json.dumps(argv))
  shell='set -e\nsource '+shlex.quote(cfg['cann']+'/set_env.sh')+'\nexec '+shlex.join(argv)
  p=subprocess.run(['bash','-lc',shell],capture_output=True,text=True,timeout=240)
  (build/(label+'.log')).write_text(p.stdout+p.stderr)
  r['builds'][label]=p.returncode
  if p.returncode:raise RuntimeError(label+' failed: '+(p.stdout+p.stderr)[-1800:])
 r.update(status='BUILT',kernel_sha256=hashlib.sha256((build/'kernel.o').read_bytes()).hexdigest())
except Exception as exc:
 r.update(status='BUILD_FAILED',error=str(exc)[-1800:])
(work/'build-receipt.json').write_text(json.dumps(r,indent=2))
print(json.dumps(r,separators=(',',':')))
if r['status']!='BUILT':sys.exit(1)
