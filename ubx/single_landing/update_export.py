"""Deploy pinned Python trace tools while retaining the measured device binaries."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import subprocess
import tempfile

parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
revision=cfg['revision'];assert len(revision)==40 and all(c in '0123456789abcdef' for c in revision)
state=json.loads(Path('single-active-state.json').read_text())
work=Path(tempfile.mkdtemp(prefix='ep32-export-repair-',dir='.')).resolve();repo=work/'repo'
def command(name,argv,timeout):
 p=subprocess.run(argv,capture_output=True,timeout=timeout)
 (work/(name+'.stdout')).write_bytes(p.stdout);(work/(name+'.stderr')).write_bytes(p.stderr)
 assert p.returncode==0,name
 return p.stdout
command('init',['git','init',str(repo)],15)
command('fetch',['git','-C',str(repo),'-c','http.sslVerify=false','fetch','--depth=1','https://github.com/LingquLab/TileXR.git',revision],150)
assert command('sha',['git','-C',str(repo),'rev-parse','FETCH_HEAD'],15).decode().strip()==revision
archive=work/'export-repair.tar.gz'
files=['dispatch/dispatch-release/tests/hardware/'+name for name in ('export_dispatch_trace.py','run_dispatch_node.py','clock_results.py')]
command('archive',['git','-C',str(repo),'archive','--format=tar.gz','-o',str(archive),revision,*files],30)
code='''import hashlib,json,sys,tarfile
from pathlib import Path
root=Path(sys.argv[1]);revision=sys.argv[2]
paths=[root/'build'/name for name in ('ubx_dispatch_ep32.o','ubx_dispatch_round_barrier.o','libubx_dispatch_host.so','ubx_dispatch_hardware_ep32')]
before={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
with tarfile.open(root/'export-repair.tar.gz') as tar:
 for member in tar.getmembers():
  assert (member.isfile() or member.isdir()) and '..' not in Path(member.name).parts and not Path(member.name).is_absolute()
  if member.isfile(): assert member.name.endswith('.py')
 tar.extractall(root/'operator')
after={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
assert before==after
(root/'test-harness-revision').write_text(revision)
print(json.dumps({'root':str(root),'harness_revision':revision,'business_binaries_preserved':True,'artifacts':before},separators=(',',':')))
'''
def deploy(item):
 host,v=item;root=v['root']
 command(host+'-upload',['scp','-o','BatchMode=yes',str(archive),'root@'+host+':'+root+'/'],90)
 p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','root@'+host,'python3 - '+root+' '+revision],input=code.encode(),capture_output=True,timeout=45)
 return {'host':host,'exit':p.returncode,'result':json.loads(p.stdout) if p.returncode==0 else {'error':p.stderr.decode(errors='replace')[-500:]}}
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(deploy,state['hosts'].items()))
assert all(r['exit']==0 for r in results),json.dumps(results)
state['test_harness_revision']=revision
Path('single-active-state.json').write_text(json.dumps(state),encoding='utf-8')
print(json.dumps({'operator_revision':state['revision'],'harness_revision':revision,'hosts':results},separators=(',',':')))
