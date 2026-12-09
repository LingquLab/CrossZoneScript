"""Apply a pinned verifier-only MR fix equally to baseline/candidate roots and prove device binaries unchanged."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import re
import subprocess
import tempfile


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    cfg=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    candidate,harness=cfg['candidate'],cfg['harness']
    assert all(re.fullmatch('[0-9a-f]{40}',x) for x in (candidate,harness))
    namespace=Path('ep32-planning-'+candidate[:7]).resolve()
    state_path=namespace/'prepare-state.json'
    state=json.loads(state_path.read_text())
    assert state['stage']=='build-finished' and state['revisions'][1]==candidate
    receipt=namespace/('host-update-'+harness[:7]+'.json')
    assert not receipt.exists(),'Inspect existing host-update receipt before replaying'
    work=Path(tempfile.mkdtemp(prefix='host-update-',dir=namespace))
    record=dict(candidate=candidate,test_harness_revision=harness,status='RUNNING',results=[])
    def save(): receipt.write_text(json.dumps(record,indent=2),encoding='utf-8')
    def command(name,argv,timeout):
        p=subprocess.run(argv,capture_output=True,timeout=timeout)
        (work/(name+'.stdout')).write_bytes(p.stdout);(work/(name+'.stderr')).write_bytes(p.stderr)
        assert p.returncode==0,name+' failed; inspect retained logs'
        return p.stdout
    save()
    try:
        repo=work/'repo'
        command('init',['git','init',str(repo)],15)
        command('fetch',['git','-C',str(repo),'-c','http.sslVerify=false','fetch','--depth=1',
                'https://github.com/LingquLab/TileXR.git',harness],150)
        assert command('sha',['git','-C',str(repo),'rev-parse','FETCH_HEAD'],15).decode().strip()==harness
        archive=work/'verifier.tar.gz'
        command('archive',['git','-C',str(repo),'archive','--format=tar.gz','-o',str(archive),harness,
                'dispatch/dispatch-release/tests/hardware/dispatch_hardware.cpp'],30)
        remote=b'''set -eo pipefail
root=$1
revision=$2
cd "$root"
exec >"host-update-$revision.log" 2>&1
python3 - <<'HASH'
import hashlib,json
from pathlib import Path
names=('ubx_dispatch_ep32.o','ubx_dispatch_round_barrier.o','ubx_clock_wait.o')
Path('host-update-before.json').write_text(json.dumps({n:hashlib.sha256((Path('build')/n).read_bytes()).hexdigest() for n in names}))
HASH
cp -p operator/dispatch/dispatch-release/tests/hardware/dispatch_hardware.cpp "dispatch_hardware.before-$revision.cpp"
tar -xzf "verifier-$revision.tar.gz" -C operator
. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh
cmake --build build --target ubx_dispatch_hardware_ep32 -j4
python3 - "$revision" <<'HASH'
import hashlib,json,sys
from pathlib import Path
before=json.loads(Path('host-update-before.json').read_text())
after={n:hashlib.sha256((Path('build')/n).read_bytes()).hexdigest() for n in before}
assert before==after,'Verifier-only build changed device binary'
record={'test_harness_revision':sys.argv[1],'device_binaries_unchanged':True,'device_hashes':after,
'worker_sha256':hashlib.sha256(Path('build/ubx_dispatch_hardware_ep32').read_bytes()).hexdigest()}
Path('host-update-result.json').write_text(json.dumps(record))
Path('.ubx-test-harness-revision').write_text(sys.argv[1])
HASH
'''
        items=[]
        for build in state['builds']:
            for host,entry in build['hosts'].items():
                root=entry['root'];label=build['revision'][:7]+'-'+host
                command(label+'-upload',['scp','-o','BatchMode=yes',str(archive),
                        'root@'+host+':'+root+'/verifier-'+harness+'.tar.gz'],90)
                items.append((build['revision'],host,root))
        def update(item):
            revision,host,root=item
            p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,
                    'bash -s -- '+root+' '+harness],input=remote,capture_output=True,timeout=240)
            label=revision[:7]+'-'+host
            (work/(label+'.stdout')).write_bytes(p.stdout);(work/(label+'.stderr')).write_bytes(p.stderr)
            row=dict(revision=revision,host=host,root=root,exit=p.returncode)
            if p.returncode==0:
                out=command(label+'-result',['ssh','-o','BatchMode=yes','root@'+host,'cat '+root+'/host-update-result.json'],20)
                row['evidence']=json.loads(out)
            return row
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            record['results']=list(pool.map(update,items))
        assert all(r['exit']==0 and r['evidence']['device_binaries_unchanged'] for r in record['results']), 'Inspect verifier compile logs'
        for build in state['builds']:
            build['test_harness_revision']=harness
            build['host_update_results']=[r for r in record['results'] if r['revision']==build['revision']]
        state['test_harness_revision']=harness
        state_path.write_text(json.dumps(state,indent=2),encoding='utf-8')
        record['status']='EXITED';save()
    except Exception as error:
        record.update(status='FAILED',error=str(error));save()
    print(json.dumps(record,separators=(',',':')))
    return 0 if record['status']=='EXITED' else 1


if __name__=='__main__':
    try: raise SystemExit(main())
    except Exception as error:
        print(json.dumps(dict(error=str(error)),separators=(',',':')));raise SystemExit(1)
