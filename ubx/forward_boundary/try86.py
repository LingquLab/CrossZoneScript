"""Reuse verified green archives, build on .86, wait for idle cards, then run if available."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

host='90.90.93.86'
revision='aebbbdff8495557db896c9e78eddb6ec30447b0e'
root='/root/ubx-intra-forward-'+revision[:12]
expected={'source.tar.gz':'e6f5edd4596885abeb9df67d642c7f37f526b12463f0f2c0d6452c50fea6634c',
          'spdlog.tar.gz':'5d6f962d53a7ab44af261d7ae734b6ac8d2b622586a1a0633894d2c60bf7715f',
          'picojson.tar.gz':'0727155380144b1fb89151e5af1ed5970daac6c73837932a23c196a3b0299801'}
workspace=None
for candidate in Path('.').glob('forward-build-*'):
    if all((candidate/name).is_file() and hashlib.sha256((candidate/name).read_bytes()).hexdigest()==digest
           for name,digest in expected.items()):
        workspace=candidate
        break
assert workspace is not None,'previously verified green archives unavailable'
ssh=['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','root@'+host]
p=subprocess.run(ssh+['mkdir','-p',root],capture_output=True,timeout=30)
assert p.returncode==0,'remote directory preparation failed'
for name in expected:
    p=subprocess.run(['scp','-o','BatchMode=yes',str(workspace/name),'root@'+host+':'+root+'/'],capture_output=True,timeout=180)
    assert p.returncode==0,'archive upload failed: '+name
script=Path(__file__).with_name('remote_build.sh').read_text().encode()
p=subprocess.run(ssh+['bash','-s','--',root,revision],input=script,capture_output=True,timeout=900)
print(json.dumps({'host':host,'build_exit':p.returncode,'build':p.stdout.decode(errors='replace')[-14000:],
                  'ssh_error':p.stderr.decode(errors='replace')[-1000:]}),flush=True)
if p.returncode:
    sys.exit(p.returncode)
wait=Path(__file__).with_name('wait_idle.py').read_bytes()
p=subprocess.run(ssh+['python3','-'],input=wait,capture_output=True,timeout=150)
assert p.returncode==0,'occupancy wait failed'
state=json.loads(p.stdout)
print(json.dumps({'host':host,'occupancy':state}),flush=True)
if not state['all_idle']:
    print(json.dumps({'test_launched':False,'reason':'devices remain busy','built_root':root}),flush=True)
    sys.exit(0)
p=subprocess.run([sys.executable,str(Path(__file__).with_name('run_uploaded86.py'))],capture_output=True,timeout=750)
print(p.stdout.decode(errors='replace'),flush=True)
if p.stderr:
    print(json.dumps({'runner_error':p.stderr.decode(errors='replace')[-2000:]}))
sys.exit(p.returncode)
