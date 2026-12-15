"""Copy exactly one saved Rank0 profile ZIP to green PC; never merge traces."""
import hashlib
import io
import json
from pathlib import Path
import shlex
import shutil
import subprocess
import zipfile


def collect(root,run,host,container,output,port=22):
    assert all(c.isalnum() or c in '-_' for c in run)
    assert root.startswith('/') and '\n' not in root
    assert container and all(c.isalnum() or c in '-_.' for c in container)
    ssh=Path('C:/Windows/System32/OpenSSH/ssh.exe')
    ssh=str(ssh) if ssh.is_file() else shutil.which('ssh')
    def command(code):
        inner=shlex.join(['ssh','-T','-p',str(port),'-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,
            shlex.join(['docker','exec',container,'python3','-B','-c',code])])
        return [ssh,'-T','-o','BatchMode=yes','-o','ConnectTimeout=8','-p','8120','root@7.221.134.132',inner]
    probe='''import hashlib,json,pathlib
folder=pathlib.Path(ROOT_VALUE)/'runtime/results'/RUN_VALUE
row=json.loads((folder/'rank0000.json').read_text());assert row['rank']==0 and row['pass_'] and row['mode']=='profile'
p=pathlib.Path(row['trace_zip']);assert p.is_relative_to(folder) and p.name=='rank0000_profile.zip' and not p.is_symlink()
assert p.stat().st_size<=32*1024*1024 and hashlib.sha256(p.read_bytes()).hexdigest()==row['trace_zip_sha256']
print(json.dumps(dict(path=str(p),sha256=row['trace_zip_sha256'],bytes=p.stat().st_size,rank=0,commit=row['commit'],bs=row['bs'],run_id=row['run_id'] if 'run_id' in row else RUN_VALUE)))
'''.replace('ROOT_VALUE',repr(root)).replace('RUN_VALUE',repr(run))
    p=subprocess.run(command(probe),capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=60)
    assert p.returncode==0,'Rank0 metadata query failed'
    meta=json.loads(p.stdout)
    code='import pathlib,sys;p=pathlib.Path('+repr(meta['path'])+');sys.stdout.buffer.write(p.read_bytes())'
    p=subprocess.run(command(code),capture_output=True,timeout=120)
    assert p.returncode==0 and len(p.stdout)==meta['bytes'] and hashlib.sha256(p.stdout).hexdigest()==meta['sha256']
    with zipfile.ZipFile(io.BytesIO(p.stdout)) as archive:
        assert set(archive.namelist())=={'rank0000_timer.csv','rank0000_timer.json'} and archive.testzip() is None
    target=Path(output);target.mkdir(parents=True,exist_ok=True);path=target/(run+'-rank0000_profile.zip')
    if path.exists():assert hashlib.sha256(path.read_bytes()).hexdigest()==meta['sha256']
    else:path.write_bytes(p.stdout)
    return dict(stage='rank0_profile_collected',pass_=True,rank=0,path=str(path),bytes=meta['bytes'],sha256=meta['sha256'],
        commit=meta['commit'],bs=meta['bs'],test_relaunched=False,other_ranks_contacted=False,merged=False)
