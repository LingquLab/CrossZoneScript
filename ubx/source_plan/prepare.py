"""Fetch pinned archives on green, upload to the authorized pair and compile in new roots."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import re
import subprocess
import tempfile

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
revision=cfg['revision'];assert re.fullmatch('[0-9a-f]{40}',revision)
namespace=Path(cfg['namespace']);assert re.fullmatch(r'ep32-source-plan-[a-z0-9-]+',str(namespace))
preflight=json.loads((namespace/'preflight.json').read_text())
inventory=json.loads(Path(__file__).with_name('env_list.json').read_text())
hosts=[row['host'] for row in inventory['environments']]
assert [row['host'] for row in preflight]==hosts and all(row['exit']==0 for row in preflight)
state_path=namespace/'prepare-state.json'
resume=cfg.get('resume_fetch_after_diagnosis') is True
log_prefix='resume1-' if resume else ''
if resume:
 state=json.loads(state_path.read_text())
 assert state['revision']==revision and state['status']=='FAILED' and state['stage']=='fetch-clock' and not state['hosts']
 work=Path(state['green_work']);assert work.is_dir() and work.parent.resolve()==namespace.resolve()
 prior=namespace/'prepare-state-before-resume1.json';assert not prior.exists(),'Inspect previous recovery before retrying'
 prior.write_text(json.dumps(state,indent=2),encoding='utf-8')
 state.update(status='RUNNING',stage='resume-fetch');state.pop('error',None)
else:
 assert not state_path.exists(),'Inspect previous preparation before repeating'
 work=Path(tempfile.mkdtemp(prefix='source-archives-',dir=namespace)).resolve()
 state=dict(revision=revision,test_harness_revision=revision,status='RUNNING',stage='fetch',green_work=str(work),hosts={})
def save():state_path.write_text(json.dumps(state,indent=2),encoding='utf-8')
def command(name,args,timeout,input=None):
 p=subprocess.run(args,input=input,capture_output=True,timeout=timeout)
 (work/(log_prefix+name+'.stdout')).write_bytes(p.stdout);(work/(log_prefix+name+'.stderr')).write_bytes(p.stderr)
 if p.returncode:raise RuntimeError(name+' failed; inspect saved diagnostics')
 return p.stdout
save()
revisions=[('operator','https://github.com/LingquLab/TileXR.git',revision,['dispatch/dispatch-release']),
 ('runtime','https://github.com/LingquLab/TileXR.git','0797410beab1da40800611affc9c512cd42525ba',[]),
 ('clock','https://github.com/LingquLab/TileXR.git','3c7195b5fc8bc1584fcb05f891bc32d07e359dff',[]),
 ('spdlog','https://github.com/gabime/spdlog.git','d5275e3343c4dca4feb9fa772199181509f2a657',[]),
 ('picojson','https://github.com/kazuho/picojson.git','25fc213cca61ea22b3c2e4db8def9927562ba5f7',[])]
try:
 archives=[]
 for name,url,rev,paths in revisions:
  state['stage']='fetch-'+name;save();repo=work/(name+'-git')
  if not (repo/'.git').is_dir(): command(name+'-init',['git','init',str(repo)],15)
  present=subprocess.run(['git','-C',str(repo),'cat-file','-e',rev+'^{commit}'],capture_output=True,timeout=15)
  if present.returncode:
   command(name+'-fetch',['git','-C',str(repo),'-c','http.sslVerify=false','-c','http.version=HTTP/1.1','fetch','--depth=1',url,rev],150)
  assert command(name+'-sha',['git','-C',str(repo),'rev-parse',rev+'^{commit}'],15).decode().strip()==rev
  archive=work/(name+'.tar.gz')
  command(name+'-archive',['git','-C',str(repo),'archive','--format=tar.gz','-o',str(archive),rev,*paths],45)
  archives.append(archive)
 state['stage']='upload';save()
 for host in hosts:
  root=command(host+'-mkdir',['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,
    'mktemp -d /root/ubx-ep32-source-'+revision[:7]+'.XXXXXXXX'],20).decode().strip()
  assert re.fullmatch('/root/ubx-ep32-source-'+revision[:7]+r'\.[A-Za-z0-9]+',root)
  state['hosts'][host]=dict(root=root);save()
  for archive in archives:
   command(host+'-'+archive.stem,['scp','-o','BatchMode=yes',str(archive),'root@'+host+':'+root+'/'],150)
 state['stage']='build';save()
 build_script=Path(__file__).parents[1]/'single_landing'/'build.sh'
 def build(host):
  root=state['hosts'][host]['root']
  p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'bash -s -- '+root],
    input=build_script.read_bytes(),capture_output=True,timeout=1100)
  (work/(host+'-build.stdout')).write_bytes(p.stdout);(work/(host+'-build.stderr')).write_bytes(p.stderr)
  diagnose='''import json,sys\nfrom pathlib import Path\nr=Path(sys.argv[1]);stage=(r/'last-stage').read_text().strip()\nerrors=[]\nfor name in ('runtime-configure.log','runtime-build.log','clock-configure.log','clock-build.log','operator-configure.log','operator-build.log','setup.log'):\n p=r/name\n if p.is_file():\n  lines=p.read_text(errors='replace').splitlines()\n  selected=[line[:450] for line in lines if 'error:' in line or 'CMake Error' in line or 'not found' in line]\n  if selected:errors.append(dict(file=name,lines=selected[:5]))\nprint(json.dumps(dict(stage=stage,errors=errors[-3:]),separators=(',',':')))\n'''
  q=subprocess.run(['ssh','-o','BatchMode=yes','root@'+host,'python3 - '+root],input=diagnose.encode(),capture_output=True,timeout=20)
  return dict(host=host,root=root,exit=p.returncode,diagnostic=json.loads(q.stdout) if q.returncode==0 else dict(error='diagnostic failed'))
 with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(build,hosts))
 state.update(status='EXITED' if all(r['exit']==0 for r in results) else 'FAILED',stage='build-finished',results=results);save()
 output=json.dumps(state,separators=(',',':'));assert len(output.encode())<6500;print(output)
 assert all(r['exit']==0 for r in results),'Inspect retained build evidence before repeating'
except Exception as error:
 state.update(status='FAILED',error=str(error));save()
 raise
