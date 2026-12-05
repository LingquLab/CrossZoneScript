"""Fetch immutable sources on green, copy archives, and build on the two servers."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import subprocess
import tempfile

parser=argparse.ArgumentParser()
parser.add_argument('--args-file',type=Path,required=True)
cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
revision=cfg['revision']
assert len(revision)==40 and all(c in '0123456789abcdef' for c in revision)
work=Path(tempfile.mkdtemp(prefix='ep32-single-prepare-',dir='.')).resolve()
state={'revision':revision,'green_work':str(work),'hosts':{}}
state_path=Path('single-prepare-state.json')
def save(): state_path.write_text(json.dumps(state),encoding='utf-8')
def command(name,argv,timeout,input=None):
    p=subprocess.run(argv,input=input,capture_output=True,timeout=timeout)
    (work/(name+'.stdout')).write_bytes(p.stdout)
    (work/(name+'.stderr')).write_bytes(p.stderr)
    if p.returncode: raise RuntimeError(name+' failed, exit '+str(p.returncode))
    return p.stdout
save()
try:
    revisions=[('operator','https://github.com/LingquLab/TileXR.git',revision,['dispatch/dispatch-release']),
               ('runtime','https://github.com/LingquLab/TileXR.git','0797410beab1da40800611affc9c512cd42525ba',[]),
               ('clock','https://github.com/LingquLab/TileXR.git','3c7195b5fc8bc1584fcb05f891bc32d07e359dff',[]),
               ('spdlog','https://github.com/gabime/spdlog.git','d5275e3343c4dca4feb9fa772199181509f2a657',[]),
               ('picojson','https://github.com/kazuho/picojson.git','25fc213cca61ea22b3c2e4db8def9927562ba5f7',[])]
    archives=[]
    for name,url,rev,paths in revisions:
        state['stage']='fetch-'+name;save()
        repo=work/(name+'-git')
        command(name+'-init',['git','init',str(repo)],15)
        command(name+'-fetch',['git','-C',str(repo),'-c','http.sslVerify=false','fetch','--depth=1',url,rev],150)
        assert command(name+'-sha',['git','-C',str(repo),'rev-parse','FETCH_HEAD'],15).decode().strip()==rev
        archive=work/(name+'.tar.gz')
        command(name+'-archive',['git','-C',str(repo),'archive','--format=tar.gz','-o',str(archive),rev,*paths],45)
        archives.append(archive)
    state['stage']='deploy';save()
    for host in ('90.90.93.188','90.90.93.79'):
        ssh=['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','root@'+host]
        root=command(host+'-mkdir',ssh+['mktemp -d /root/ubx-ep32-single-'+revision[:12]+'.XXXXXXXX'],20).decode().strip()
        assert root.startswith('/root/ubx-ep32-single-'+revision[:12]+'.')
        state['hosts'][host]={'root':root};save()
        for archive in archives:
            command(host+'-upload-'+archive.stem,['scp','-o','BatchMode=yes',str(archive),'root@'+host+':'+root+'/'],120)
    state['stage']='build';save()
    script=Path(__file__).with_name('build.sh').read_bytes()
    def build(host):
        root=state['hosts'][host]['root']
        try:
            p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','root@'+host,'bash -s -- '+root],input=script,capture_output=True,timeout=900)
            (work/(host+'-build.stdout')).write_bytes(p.stdout)
            (work/(host+'-build.stderr')).write_bytes(p.stderr)
            # Build logs stay remote. Return only stage and compact compiler diagnostics on failure.
            q=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','root@'+host,'cat '+root+'/last-stage'],capture_output=True,text=True,timeout=20)
            return {'host':host,'root':root,'exit':p.returncode,'stage':q.stdout.strip()}
        except subprocess.TimeoutExpired: return {'host':host,'root':root,'error':'build timeout'}
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(build,state['hosts']))
    state['stage']='build-finished';state['results']=results;save()
    print(json.dumps(state,separators=(',',':')))
    assert all(r.get('exit')==0 for r in results),'Inspect the saved build stage before retrying'
except Exception as exc:
    state['error']=str(exc);save()
    print(json.dumps(state,separators=(',',':')))
    raise SystemExit(1)
