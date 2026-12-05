"""Update only the operator checkout, reusing the already built pinned dependencies."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import subprocess
import tempfile

parser=argparse.ArgumentParser()
parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
state=json.loads(Path('single-prepare-state.json').read_text())
assert state['stage']=='build-finished' and all(r.get('exit')==0 for r in state['results'])
revision=cfg['revision']
assert len(revision)==40 and all(c in '0123456789abcdef' for c in revision)
work=Path(tempfile.mkdtemp(prefix='ep32-single-update-',dir='.')).resolve()
repo=work/'repo'
def command(name,argv,timeout):
    p=subprocess.run(argv,capture_output=True,timeout=timeout)
    (work/(name+'.stdout')).write_bytes(p.stdout)
    (work/(name+'.stderr')).write_bytes(p.stderr)
    assert p.returncode==0,name
    return p.stdout
command('init',['git','init',str(repo)],15)
command('fetch',['git','-C',str(repo),'-c','http.sslVerify=false','fetch','--depth=1','https://github.com/LingquLab/TileXR.git',revision],150)
assert command('sha',['git','-C',str(repo),'rev-parse','FETCH_HEAD'],15).decode().strip()==revision
archive=work/'operator-update.tar.gz'
command('archive',['git','-C',str(repo),'archive','--format=tar.gz','-o',str(archive),revision,'dispatch/dispatch-release'],45)
script='''set -eo pipefail
root=$1
cd "$root"
exec >operator-update.log 2>&1
. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
tar -xzf operator-update.tar.gz -C operator
cmake --build build -j4
'''
def update(host):
    root=state['hosts'][host]['root']
    command(host+'-upload',['scp','-o','BatchMode=yes',str(archive),'root@'+host+':'+root+'/'],90)
    p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','root@'+host,'bash -s -- '+root],input=script.encode(),capture_output=True,timeout=420)
    return {'host':host,'root':root,'exit':p.returncode}
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(update,state['hosts']))
record={'revision':revision,'green_work':str(work),'hosts':state['hosts'],'results':results}
Path('single-active-state.json').write_text(json.dumps(record),encoding='utf-8')
print(json.dumps(record,separators=(',',':')))
assert all(r['exit']==0 for r in results),'Read operator-update.log before retrying'
