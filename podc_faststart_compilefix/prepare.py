"""Fetch private source on green PC, transfer through bastion, build offline on .57."""
from datetime import datetime,timezone
import hashlib,io,json,shutil,subprocess,tarfile
from pathlib import Path
from transport import WORK,ROOT,COMMITS,run,rpc,inside,put_file

REPO='https://github.com/SilentEmotion/DeepGEMM-Ascend-private.git'
SUBMODULES={'third-party/deep-jit':'https://github.com/deepseek-ai/DeepJIT.git','third-party/magic_enum':'https://github.com/Neargye/magic_enum.git'}

def fetch(repo,url,commit,ref):
 if not (repo/'HEAD').is_file():run(['git','init','--bare',str(repo)])
 run(['git','-C',str(repo),'fetch','--depth=1','--no-tags',url,commit+':'+ref],180)
 assert run(['git','-C',str(repo),'rev-parse',ref],text=True).strip()==commit

def source_archive(name,commit):
 # Reuse the complete, previously fetched exact source instead of retrying GitHub.
 saved=Path('D:/7_server_check/crose-zone/podc-fast-start-ec797c0-64p-948612e9')/(name+'-source.tar.gz')
 if saved.is_file():
  with tarfile.open(saved) as archive:
   manifest=json.loads(archive.extractfile('source-manifest.json').read())
   assert manifest['commit']==commit
   observed={}
   for member in archive:
    assert not Path(member.name).is_absolute() and '..' not in Path(member.name).parts
    if member.isfile() and member.name!='source-manifest.json':
     observed[member.name]=hashlib.sha256(archive.extractfile(member).read()).hexdigest()
   assert observed==manifest['files'],'Saved archive does not match its complete source manifest'
  target=WORK/(name+'-source.tar.gz');shutil.copyfile(saved,target)
  assert hashlib.sha256(target.read_bytes()).digest()==hashlib.sha256(saved.read_bytes()).digest()
  return target
 repo=WORK/'source.git';fetch(repo,REPO,commit,'refs/candidates/'+name)
 streams=[run(['git','-c','core.autocrlf=false','-c','core.eol=lf','-C',str(repo),'archive','--format=tar',commit],100)]
 pins={}
 for path,url in SUBMODULES.items():
  pin=run(['git','-C',str(repo),'rev-parse',commit+':'+path],text=True).strip();pins[path]=pin
  sub=WORK/(Path(path).name+'.git');fetch(sub,url,pin,'refs/candidates/pinned')
  streams.append(run(['git','-c','core.autocrlf=false','-c','core.eol=lf','-C',str(sub),'archive','--format=tar','--prefix='+path+'/',pin,'include'],100))
 target=WORK/(name+'-source.tar.gz');digests={}
 with tarfile.open(target,'w:gz') as out:
  for data in streams:
   with tarfile.open(fileobj=io.BytesIO(data)) as archive:
    for member in archive:
     content=archive.extractfile(member).read() if member.isfile() else None
     if content is not None:digests[member.name]=hashlib.sha256(content).hexdigest()
     out.addfile(member,io.BytesIO(content) if content is not None else None)
  manifest=json.dumps(dict(commit=commit,submodules=pins,files=digests),indent=2).encode()
  info=tarfile.TarInfo('source-manifest.json');info.size=len(manifest);out.addfile(info,io.BytesIO(manifest))
 return target

def main():
 WORK.mkdir(parents=True,exist_ok=True)
 state=dict(stage='pc_fetch',pass_=False,commits=COMMITS,npu_operator_launched=False,occupancy_checked=False)
 def save():
  state['observed_at_utc']=datetime.now(timezone.utc).isoformat();(WORK/'prepare-state.json').write_text(json.dumps(state,indent=2),encoding='utf-8')
 try:
  files=[]
  for name,commit in COMMITS.items():files.append((source_archive(name,commit),ROOT+'/'+name+'/source.tar.gz'))
  here=Path(__file__).parent
  for name in ['build_server.py','offline_cache.py','cache_tools.py','native_key.py','compile_fix.py']:files.append((here/name,ROOT+'/'+name))
  state['stage']='transfer_to_build_host';save()
  for src,dst in files:put_file('7.248.102.57',src,dst)
  source='import pathlib,subprocess,json\nROOT='+repr(ROOT)+'\nsubprocess.run(["docker","exec","deepep_test","mkdir","-p",ROOT],check=True,capture_output=True)\n'
  for _,dst in files:
   source+='subprocess.run(["docker","exec","deepep_test","mkdir","-p",'+repr(str(Path(dst).parent).replace('\\','/'))+'],check=True,capture_output=True)\n'
   source+='subprocess.run(["docker","cp",'+repr(dst)+',"deepep_test:"+'+repr(dst)+'],check=True,capture_output=True,timeout=60)\n'
  source+='print(json.dumps(dict(pass_=True)))\n';rpc('7.248.102.57',source,180)
  state['stage']='offline_build';save()
  # All stdout from build subprocesses is captured in task logs; only bounded JSON returns.
  code='import os,subprocess,sys\nos.environ["LD_LIBRARY_PATH"]='+repr('/usr/local/Ascend/cann-9.3.0.P257/tools/hcc/aarch64-target-linux-gnu/lib64')+'+":"+os.environ.get("LD_LIBRARY_PATH","")\np=subprocess.run([sys.executable,'+repr(ROOT+'/build_server.py')+'],capture_output=True,text=True,timeout=1550)\nsys.stdout.write(p.stdout)\nsys.stderr.write(p.stderr)\nraise SystemExit(p.returncode)\n'
  result=inside('7.248.102.57',code,1580);state['build_result']=result
  state['pass_']=result['pass_'];state['stage']='offline_ready' if result['pass_'] else 'offline_failed'
 except Exception as exc:state.update(error_type=type(exc).__name__,error=str(exc)[-1200:])
 save();print(json.dumps(state));return 0 if state['pass_'] else 1

if __name__=='__main__':raise SystemExit(main())
