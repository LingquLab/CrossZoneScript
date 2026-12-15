"""Fetch a fixed candidate and dependencies on green, then upload and build on the selected host."""
import argparse,hashlib,json,os,re,shlex,shutil,subprocess,tarfile,tempfile
from pathlib import Path
HOST='root@90.90.93.188'
OPTIONS=['-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes']
DEPS='/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79'

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file',type=Path,required=True)
 args=json.loads(p.parse_args().args_file.read_text(encoding='utf-8'));revision=args['revision']
 assert re.fullmatch('[0-9a-f]{40}',revision)
 source_repository=args.get('source_repository','LingquLab/TileXR')
 assert source_repository in ('LingquLab/TileXR','Choasp/UBX')
 runtime_revision=args.get('runtime_revision',revision)
 assert re.fullmatch('[0-9a-f]{40}',runtime_revision)
 source_kind='ubx' if source_repository=='Choasp/UBX' else 'tilexr'
 host=args.get('host',HOST);assert host in ('root@90.90.93.188','root@90.90.93.84','root@90.90.93.184','root@90.90.93.79')
 deps=args.get('deps',DEPS)
 clock_source=args.get('clock_source',deps+'/clock-source')
 clock_install=args.get('clock_install',deps+'/clock-install')
 qualification=args.get('qualification','/root/ubx-hccl-qualification/839f2fe249db2e7dab67/record.json')
 probe_only=args.get('probe_only',False);assert isinstance(probe_only,bool)
 nda_probe=args.get('nda_probe',False);assert isinstance(nda_probe,bool)
 runtime_only=args.get('runtime_only',False);assert isinstance(runtime_only,bool)
 operator_only=args.get('operator_only',False);assert isinstance(operator_only,bool)
 operator_test=args.get('operator_test',False);assert isinstance(operator_test,bool)
 dual_test=args.get('dual_test',False);assert isinstance(dual_test,bool)
 assert sum((runtime_only,operator_only,operator_test,dual_test,nda_probe,probe_only))<=1
 build_mode='dual-test' if dual_test else ('operator-test' if operator_test else ('operator' if operator_only else ('runtime' if runtime_only else ('nda-probe' if nda_probe else ('probe' if probe_only else 'full')))))
 if operator_test and args.get('clock_aligned',False):build_mode='operator-clock-test'
 tail_diagnostics=args.get('tail_diagnostics',False);assert isinstance(tail_diagnostics,bool)
 tail_mode='ON' if tail_diagnostics else 'OFF'
 sq_diagnostics=args.get('sq_diagnostics',False);assert isinstance(sq_diagnostics,bool)
 sq_mode='ON' if sq_diagnostics else 'OFF'
 root='/root/ubx-ep16-urma-'+revision[:12]
 win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
 ssh=str(win) if win.exists() else shutil.which('ssh');scp=str(win.with_name('scp.exe')) if win.exists() else shutil.which('scp')
 log=Path('urma-ep16-stage-'+host.rsplit('.',1)[1]+'-'+revision[:12]+'.log')
 def call(command,timeout=180,payload=None):
  r=subprocess.run(command,input=payload,capture_output=True,timeout=timeout)
  with log.open('ab') as out:out.write(r.stdout);out.write(r.stderr)
  if r.returncode:raise RuntimeError('stage command failed; evidence retained in '+str(log))
  return r.stdout
 def remote(command,timeout=120,payload=None):return call([ssh,*OPTIONS,host,shlex.join(command)],timeout,payload)
 state=json.loads(remote(['python3','-c','import pathlib,json,sys;p=pathlib.Path(sys.argv[1]);print(json.dumps({"exists":p.exists(),"status":(p/"build-status.txt").read_text().strip() if (p/"build-status.txt").exists() else None}))',root]))
 if state['exists']:
  if probe_only and args.get('resume_prerequisites',False) and state['status']=='prerequisites 1':
   digest=remote(['sha256sum',root+'/bundle.tar']).decode().split()[0]
   script=Path(__file__).with_name('observer_build.sh').read_bytes().replace(b'\r\n',b'\n')
   remote(['bash','-s','--',root,revision,digest,deps,qualification,'probe',tail_mode,sq_mode,clock_source,clock_install,args.get('cann_env',''),source_kind,runtime_revision],1400,script)
   print(json.dumps(dict(built=True,revision=revision,root=root,host=host,resumed=True)));return
  assert remote(['cat',root+'/build-cq-observer-diagnostics']).decode().strip()=='ON'
  assert state['status']=='complete 0','existing build must be inspected, not replayed'
  assert remote(['cat',root+'/build-revision']).decode().strip()==revision
  if source_kind=='ubx':
   assert remote(['cat',root+'/build-runtime-revision']).decode().strip()==runtime_revision
   assert remote(['cat',root+'/build-source-kind']).decode().strip()=='ubx'
  saved_build=remote(['python3','-c','import pathlib,sys;p=pathlib.Path(sys.argv[1]);print(p.read_text().strip() if p.exists() else "")',root+'/build-mode']).decode().strip()
  assert not saved_build or saved_build==build_mode,'existing build mode differs'
  saved_mode=remote(['python3','-c','import pathlib,sys;p=pathlib.Path(sys.argv[1]);print(p.read_text().strip() if p.exists() else "OFF")',root+'/build-tail-diagnostics']).decode().strip()
  assert saved_mode==tail_mode,'existing build diagnostic mode differs; inspect instead of rebuilding'
  print(json.dumps(dict(built=True,revision=revision,root=root,host=host,reused=True)));return
 with tempfile.TemporaryDirectory(prefix='ubx79-',ignore_cleanup_errors=True) as tmp:
  work=Path(tmp).resolve();repo=work/'candidate'
  call(['git','init','--quiet',str(repo)])
  call(['git','-c','http.version=HTTP/1.1','-c','http.https://github.com/.sslVerify=false','-C',str(repo),'fetch','--no-tags','--depth=1','https://github.com/'+source_repository+'.git',revision],240)
  assert call(['git','-C',str(repo),'rev-parse','FETCH_HEAD']).decode().strip()==revision
  archives=[]
  target=work/'source.tar.gz';call(['git','-C',str(repo),'archive','--format=tar.gz','-o',str(target),revision],240);archives.append(target)
  runtime_repo=repo
  if source_kind=='ubx':
   entry=call(['git','-C',str(repo),'ls-tree',revision,'third_party/TileXR']).decode().split()
   assert entry[0]=='160000' and entry[2]==runtime_revision,'runtime gitlink binding mismatch'
   runtime_repo=work/'runtime'
   call(['git','init','--quiet',str(runtime_repo)])
   call(['git','-c','http.version=HTTP/1.1','-c','http.https://github.com/.sslVerify=false','-C',str(runtime_repo),'fetch','--no-tags','--depth=1','https://github.com/LingquLab/TileXR.git',runtime_revision],240)
   assert call(['git','-C',str(runtime_repo),'rev-parse','FETCH_HEAD']).decode().strip()==runtime_revision
   target=work/'runtime.tar.gz';call(['git','-C',str(runtime_repo),'archive','--format=tar.gz','-o',str(target),runtime_revision],240);archives.append(target)
  else:
   assert runtime_revision==revision,'single-tree runtime revision mismatch'
  for name,url in [('spdlog','https://github.com/gabime/spdlog.git'),('picojson','https://github.com/kazuho/picojson.git')]:
   entry=call(['git','-C',str(runtime_repo),'ls-tree',runtime_revision,'3rdparty/'+name]).decode().split()
   assert entry[0]=='160000';sha=entry[2];dep=work/name
   call(['git','init','--quiet',str(dep)])
   call(['git','-c','http.version=HTTP/1.1','-c','http.https://github.com/.sslVerify=false','-C',str(dep),'fetch','--no-tags','--depth=1',url,sha],240)
   assert call(['git','-C',str(dep),'rev-parse','FETCH_HEAD']).decode().strip()==sha
   target=work/(name+'.tar.gz');call(['git','-C',str(dep),'archive','--format=tar.gz','-o',str(target),sha]);archives.append(target)
  bundle=work/'bundle.tar'
  with tarfile.open(bundle,'w') as out:
   for path in archives:out.add(path,arcname=path.name)
  digest=hashlib.sha256(bundle.read_bytes()).hexdigest()
  remote(['mkdir','-p',root]);call([scp,*OPTIONS,'-X','buffer=16384','-X','nrequests=1',str(bundle),host+':'+root+'/bundle.tar'],240)
  script=Path(__file__).with_name('observer_build.sh').read_bytes().replace(b'\r\n',b'\n')
  remote(['bash','-s','--',root,revision,digest,deps,qualification,build_mode,tail_mode,sq_mode,clock_source,clock_install,args.get('cann_env',''),source_kind,runtime_revision],1400,script)
 print(json.dumps(dict(built=True,revision=revision,root=root,host=host,tail_diagnostics=tail_diagnostics)))
if __name__=='__main__':main()
