# Copyright (c) 2026 TileXR Project.
# 从固定SHA归档原版和候选，独立完整构建；只使用专属目录，不运行NPU算子。
from connection import *
from control_fanout import fanout
import argparse,json,hashlib,tarfile,io,concurrent.futures,base64,re,time
scripts=base+'/scripts-'+args.get('tag','default')
def call(i,cmd,data=None,timeout=120,label='stage'):
 for attempt in range(3):
  p=cloud(i,cmd,data,timeout)
  (evidence/(label+'-'+str(i)+'-attempt'+str(attempt)+'.out')).write_bytes(p.stdout);(evidence/(label+'-'+str(i)+'-attempt'+str(attempt)+'.err')).write_bytes(p.stderr)
  if p.returncode!=255 or label not in ['runner','hostfile','sshconfig','shared-metadata']:break
  if any(t in p.stderr for t in [b'HOST IDENTIFICATION HAS CHANGED',b'Host key verification failed']):break
  time.sleep(1)
 (evidence/(label+'-'+str(i)+'.out')).write_bytes(p.stdout);(evidence/(label+'-'+str(i)+'.err')).write_bytes(p.stderr)
 assert p.returncode==0,label+' failed node '+str(i)+' code '+str(p.returncode)
 return p.stdout
runner='''#!/usr/bin/env bash
out=$1; lib=$2; shift 2
mkdir -p "$out"
rank=${OMPI_COMM_WORLD_RANK:?}
exec >> "$out/rank$rank.log" 2>&1
printf 'RUNNER rank=%s hostname=%s pid=%s\\n' "$rank" "$(hostname)" "$$"
source /usr/local/Ascend/ascend-toolkit/set_env.sh
export LD_LIBRARY_PATH="$lib:/usr/local/openmpi/lib:/usr/local/Ascend/cann-9.2.2/aarch64-linux/lib64:/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:${LD_LIBRARY_PATH:-}"
"$@"
code=$?
printf 'RUNNER_EXIT rank=%s code=%s\\n' "$rank" "$code"
exit "$code"
'''
if not args.get('reuse_setup',False):
 fanout('mkdir -p '+scripts+'; cat > '+base+'/rank_runner.sh; chmod 700 '+base+'/rank_runner.sh', runner.encode(), label='runner')
 call(0,'mkdir -p '+shared+'/summary; printf %s '+shlex.quote(json.dumps(info))+' > '+shared+'/job_meta.json',label='shared-metadata')
 hostfile=''.join(h+' slots=8\n' for h in hosts);cfg=''.join('Host '+host+'\n  Port '+str(port)+'\n' for host,port in zip(hosts,ports))+'Host *\n  BatchMode yes\n  StrictHostKeyChecking yes\n'
 call(0,'cat > '+base+'/hostfile',hostfile.encode(),label='hostfile');call(0,'cat > '+base+'/ssh_config',cfg.encode(),label='sshconfig')
 nic=args['nic'];assert re.fullmatch('[A-Za-z0-9_.:-]+',nic)
 mpi='mpirun --allow-run-as-root --prefix /usr/local/openmpi --mca plm_rsh_agent ssh --mca plm_rsh_args '+shlex.quote('-F '+base+'/ssh_config')+' --mca plm_rsh_no_tree_spawn 1 --mca routed direct --mca oob_tcp_if_include '+nic+' --mca btl_tcp_if_include '+nic+' --mca btl self,vader,tcp --bind-to none --map-by ppr:8:node --hostfile '+base+'/hostfile -n 64'
 out=call(0,'timeout 45 '+mpi+' hostname',timeout=65,label='mpi64').decode(errors='replace');reported=[line.strip() for line in out.splitlines() if line.strip() in set(names)]
 assert len(reported)==64 and all(reported.count(n)==8 for n in names)
 (evidence/'mpi-command.txt').write_text(mpi);print(json.dumps({'MPI64':'PASS','distribution':{n:reported.count(n) for n in names}}),flush=True)
else:
 assert (evidence/'mpi-command.txt').is_file() and (evidence/'health.json').is_file() and (evidence/'runtime-network.json').is_file(), 'missing verified setup evidence'
if not args.get('reuse_scripts',False):
 resources=io.BytesIO()
 with tarfile.open(fileobj=resources,mode='w:gz') as t:
  for name in ['build.sh','alltoall_verify.cpp','clock_pacing.h']:t.add(Path(__file__).parent/name,arcname=name)
 call(0,'tar xzf - -C '+scripts+'',resources.getvalue(),label='scripts')
deps={'3rdparty/picojson':'25fc213cca61ea22b3c2e4db8def9927562ba5f7','3rdparty/spdlog':'d5275e3343c4dca4feb9fa772199181509f2a657'}
for name,revision in args['versions'].items():
 assert re.fullmatch('[a-zA-Z0-9_-]+',name) and re.fullmatch('[0-9a-f]{40}',revision)
 if args.get('reuse_source_archive'):
  origin=args['reuse_source_archive'];assert re.fullmatch('[a-zA-Z0-9_-]+',origin)
  package=evidence/(origin+'.tgz');assert package.is_file(), 'verified source archive unavailable'
  with tarfile.open(package,'r:gz') as archive:
   identity=json.load(archive.extractfile('source-identity.json'))
   assert identity['revision']==revision and identity['dependencies']==deps
   names_in_archive=[m.name for m in archive.getmembers() if m.isfile()]
   assert len(names_in_archive)==len(set(names_in_archive))
   assert set(names_in_archive)==set(identity['sha256'])|{'source-identity.json'}
   for member,digest in identity['sha256'].items():
    assert member.startswith('source/') and '..' not in Path(member).parts
    assert hashlib.sha256(archive.extractfile(member).read()).hexdigest()==digest, 'cached source checksum mismatch'
  print(json.dumps(dict(reused_source_archive=origin,revision=revision,verified_files=len(identity['sha256']),archive_sha256=hashlib.sha256(package.read_bytes()).hexdigest())),flush=True)
 else:
  src=evidence/'sources'/name;src.mkdir(parents=True,exist_ok=True);log=evidence/(name+'-git.log')
  def git(cmd):
   with log.open('ab') as f:q=subprocess.run([cmd[0],'-c','core.longpaths=true',*cmd[1:]],cwd=src,stdout=f,stderr=f,timeout=240)
   assert q.returncode==0,'source staging failed '+name
  if not (src/'.git').exists():git(['git','init']);git(['git','remote','add','origin','https://github.com/LingquLab/TileXR.git'])
  git(['git','fetch','--depth=1','origin',revision]);git(['git','checkout','--detach',revision])
  cached_deps=None
  if args.get('reuse_dependency_archive'):
   dep_name=args['reuse_dependency_archive'];assert re.fullmatch('[a-zA-Z0-9_-]+',dep_name)
   cached_deps=tarfile.open(evidence/(dep_name+'.tgz'),'r:gz')
   dep_identity=json.load(cached_deps.extractfile('source-identity.json'));assert dep_identity['dependencies']==deps
   for sub,sha in deps.items():
    actual=subprocess.check_output(['git','-C',str(src),'ls-tree',revision,sub],text=True).split()
    assert actual[:3]==['160000','commit',sha], 'candidate dependency commit changed'
  else:git(['git','submodule','update','--init','--depth=1',*deps])
  assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=src,text=True).strip()==revision
  package=evidence/(name+'.tgz');hashes={}
  with tarfile.open(package,'w:gz') as target:
   for sub,sha,prefix in [('',revision,'source/'),*[(d,s,'source/'+d+'/') for d,s in deps.items()]]:
    if sub and cached_deps:
     members=[m for m in cached_deps.getmembers() if m.name.startswith(prefix)]
     assert members, 'dependency missing from verified archive'
     for member in members:
      data=cached_deps.extractfile(member).read() if member.isfile() else None
      if data is not None:
       digest=hashlib.sha256(data).hexdigest();assert dep_identity['sha256'][member.name]==digest
       hashes[member.name]=digest
      target.addfile(member,io.BytesIO(data) if data is not None else None)
     continue
    if sub:assert subprocess.check_output(['git','-C',str(src/sub),'rev-parse','HEAD'],text=True).strip()==sha
    raw=subprocess.check_output(['git','-C',str(src/sub),'archive','--format=tar','--prefix='+prefix,sha])
    with tarfile.open(fileobj=io.BytesIO(raw)) as t:
     for m in t:
      data=t.extractfile(m).read() if m.isfile() else None
      if data is not None:hashes[m.name]=hashlib.sha256(data).hexdigest()
      target.addfile(m,io.BytesIO(data) if data is not None else None)
   data=json.dumps({'revision':revision,'dependencies':deps,'sha256':hashes}).encode();m=tarfile.TarInfo('source-identity.json');m.size=len(data);target.addfile(m,io.BytesIO(data))
 remote=base+'/'+name
 call(0,'set -e; test ! -e '+remote+'; mkdir -p '+remote+'; tar xzf - -C '+remote,package.read_bytes(),timeout=180,label=name+'-source')
 for profile in args.get('profiles',['OFF','ON']):
  build=remote+'/'+profile.lower();cmd='bash '+scripts+'/build.sh '+remote+'/source '+build+' '+revision+' '+profile+' > '+remote+'/build-'+profile.lower()+'.log 2>&1'
  q=cloud(0,cmd,timeout=1200);(evidence/(name+'-'+profile+'-build.out')).write_bytes(q.stdout);(evidence/(name+'-'+profile+'-build.err')).write_bytes(q.stderr)
  if q.returncode:
   tail=call(0,'tail -n 12 '+build+'/build.log '+build+'/harness-build.log',label='failure-tail');print(tail.decode(errors='replace')[-1800:]);raise RuntimeError('build failed '+name+' '+profile)
  raw=call(0,'echo BINBEGIN; tar czf - -C '+remote+' '+profile.lower()+'/install '+profile.lower()+'/alltoall_verify '+profile.lower()+'/artifact-sha256.txt | base64 -w0; echo; echo BINEND',timeout=180,label=name+'-'+profile+'-fetch')
  binary=base64.b64decode(raw.split(b'BINBEGIN')[-1].split(b'BINEND')[0]);sha=hashlib.sha256(binary).hexdigest()
  fanout('mkdir -p '+remote+'; tar xzf - -C '+remote, binary, timeout=180, label=name+'-'+profile+'-deploy', indices=range(1,8))
  hash_rows=fanout('sha256sum '+build+'/alltoall_verify '+build+'/install/lib/libtilexr-collectives.so '+build+'/install/lib/tilexr/kernels/tilexr_alltoall_a5_kernel.o', label=name+'-'+profile+'-hash')
  rows=[base64.b64decode(row['stdout']).decode(errors='replace').splitlines()[-3:] for row in hash_rows]
  assert all(row==rows[0] for row in rows)
  call(0,'mkdir -p '+shared+'/repos/'+name+'/'+profile.lower()+'; cp '+remote+'/build-'+profile.lower()+'.log '+shared+'/summary/'+name+'-build-'+profile.lower()+'.log; cp '+build+'/artifact-sha256.txt '+shared+'/summary/'+name+'-'+profile+'-artifact-sha256.txt; cp -a '+build+'/install '+shared+'/repos/'+name+'/'+profile.lower()+'/',label='persist-artifacts')
  print(json.dumps({'shared':shared,'revision':revision,'build':build,'profiling':profile,'deployed_nodes':8,'package_sha256':sha,'identities':rows[0]}),flush=True)

  record=json.dumps(dict(build=build,source=remote+'/source',revision=revision),indent=2)
  (evidence/(name+'-'+profile.lower()+'-build.json')).write_text(record)
  if profile=='OFF' and len(args['versions'])==1:
   (evidence/(name+'-build.json')).write_text(record)
   if args.get('activate_build',True):(evidence/'active-build.json').write_text(record)
