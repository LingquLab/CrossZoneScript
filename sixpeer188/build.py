import hashlib,json,subprocess
from pathlib import Path
from transport import find_ssh
revision='ffd3a83121f9628f281cc39c1bba114b137c0dcb'
root='/root/ubx-sixpeer-e5c3f2fc'
prefix=find_ssh('90.90.93.188')
cache=Path('sixpeer-source-ffd3a83-host188');cache.mkdir()
def local(cmd,timeout=180):
 p=subprocess.run(cmd,capture_output=True,timeout=timeout)
 assert p.returncode==0,'Git preparation failed'
 return p
local(['git','init',str(cache)])
local(['git','-C',str(cache),'remote','add','origin','https://github.com/qizhiliu0639/UBX.git'])
local(['git','-C',str(cache),'fetch','--depth','1','origin',revision])
assert local(['git','-C',str(cache),'rev-parse','FETCH_HEAD']).stdout.decode().strip()==revision
archive=Path('sixpeer-source-ffd3a83-host188.tar')
with archive.open('xb') as f:
 p=subprocess.run(['git','-C',str(cache),'archive',revision],stdout=f,stderr=subprocess.PIPE,timeout=60)
assert p.returncode==0
with archive.open('rb') as f:
 p=subprocess.run([*prefix,'mkdir '+root+'/source-ffd3a83 && tar -xf - -C '+root+'/source-ffd3a83'],stdin=f,capture_output=True,timeout=120)
assert p.returncode==0,'Source upload failed'
remote=Path(__file__).with_name('remote_build.py').read_text()
p=subprocess.run([*prefix,'python3 -'],input=remote,text=True,capture_output=True,timeout=650)
Path('sixpeer188-build-command.stdout').write_text(p.stdout);Path('sixpeer188-build-command.stderr').write_text(p.stderr)
assert p.returncode==0,'Remote build failed; inspect /root/ubx-sixpeer-e5c3f2fc/build-ffd3a83.log without replay'
result=json.loads(p.stdout)
result.update(revision=revision,source_archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest())
print(json.dumps(result))
