# Copyright (c) 2026 TileXR Project.
# 将绿区已校验源码包送入专属远端目录并干净构建，不启动测试、不复用旧目标文件。
from pathlib import Path
import io,tarfile,hashlib,json,shlex,re,sys
from remote_preflight import ns,root
remote_root='/cache/grouped-validation-d6ed91a6'
logdir=root/'build-evidence';logdir.mkdir(exist_ok=True)
def call(command,data=None,timeout=120,label='query'):
 p=ns['cloud'](0,command,input=data,capture_output=True,timeout=timeout)
 (logdir/(label+'.out')).write_bytes(p.stdout);(logdir/(label+'.err')).write_bytes(p.stderr)
 if p.returncode:
  details=[line[:240] for line in (p.stdout+p.stderr).decode(errors='replace').splitlines() if re.search(r'error:|fatal|Error|not found|No such|refused|failed',line,re.I)]
  print(json.dumps({'stage':label,'status':'failed','code':p.returncode,'details':details[-6:],'evidence':str(logdir)}),flush=True)
  raise SystemExit(2)
 return p.stdout
guard='set -e; test "$(hostname)" = hyperinstance-gc5jf-00001 || exit 47; '
call(guard+'mkdir -p '+remote_root+'; df -h '+remote_root+'; findmnt -T '+remote_root+' -o TARGET,SOURCE,FSTYPE',label='storage')
resources=io.BytesIO()
with tarfile.open(fileobj=resources,mode='w:gz') as t:
 for name in ['build.sh','alltoall_verify.cpp','clock_pacing.h']:
  t.add(Path(__file__).parent/name,arcname=name)
def upload(data,path,label):
 digest=hashlib.sha256(data).hexdigest()
 cmd=guard+'mkdir -p '+shlex.quote(str(Path(path).parent).replace('\\','/'))+'; cat > '+shlex.quote(path+'.part')+'; echo '+shlex.quote(digest+'  '+path+'.part')+' | sha256sum -c -; mv '+shlex.quote(path+'.part')+' '+shlex.quote(path)
 call(cmd,data,timeout=150,label=label)
 return digest
res=resources.getvalue();upload(res,remote_root+'/scripts.tgz','scripts-upload')
call(guard+'mkdir -p '+remote_root+'/scripts; tar xzf '+remote_root+'/scripts.tgz -C '+remote_root+'/scripts',label='scripts-extract')
versions={'baseline-fixed':'47b490ad5f407fa1ab0d8096593570a584b89b9b','candidate-fixed':'970fc23d12821152f7b31baf8bf3994be5bb769a'}
for name,revision in versions.items():
 package=(root/'sources-v2'/(name+'.tgz')).read_bytes()
 digest=upload(package,remote_root+'/'+name+'.tgz',name+'-upload')
 destination=remote_root+'/'+name
 call(guard+'mkdir -p '+destination+'; test ! -e '+destination+'/source-identity.json && tar xzf '+remote_root+'/'+name+'.tgz -C '+destination,label=name+'-extract')
 print(json.dumps({'stage':'source-staged','revision':revision,'remote':destination,'package_sha256':digest}),flush=True)
for name,profile in [('baseline-fixed','OFF'),('candidate-fixed','ON'),('candidate-fixed','OFF')]:
 destination=remote_root+'/'+name
 build=destination+'/'+profile.lower()+'-v2'
 command=guard+'code=0; bash '+remote_root+'/scripts/build.sh '+destination+'/source '+build+' '+versions[name]+' '+profile
 command+=' > '+destination+'/build-'+profile.lower()+'.log 2>&1 || code=$?'
 command+='; if test "$code" != 0; then for file in '+destination+'/build-'+profile.lower()+'.log '+build+'/{configure,build,install,harness-build}.log; do if test -f "$file"; then tail -n 12 "$file"; fi; done; exit "$code"; fi'
 call(command,timeout=900,label=name+'-'+profile.lower())
 result=call(guard+'sha256sum '+build+'/alltoall_verify '+build+'/install/lib/libtilexr-collectives.so; cat '+build+'/ldd.txt',label=name+'-'+profile.lower()+'-identity')
 print(json.dumps({'stage':'built','revision':versions[name],'profiling':profile,'directory':build,'identity':result.decode(errors='replace')[:4500]}),flush=True)
