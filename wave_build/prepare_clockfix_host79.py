"""Transfer identified SDK inside green; build only private Wave, no device use."""
import base64,hashlib,json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
SDK_ARCHIVE=r'''
import json,sys,tarfile
from pathlib import Path
root=Path('/root/deepep-build-validation/ep16-compact11-sdk-4e32ddc-host81-v1')
d=json.loads((root/'receipt.json').read_text());assert d['status']=='PASS'
sdk=Path(d['sdk']).resolve()
with tarfile.open(fileobj=sys.stdout.buffer,mode='w|gz',dereference=True) as out:
 for name in ['include','src','lib','deepep-sdk.json']:
  for path in ([sdk/name] if (sdk/name).is_file() else (sdk/name).rglob('*')):
   if path.is_file():
    assert path.resolve().is_relative_to(sdk)
    out.add(path,arcname=path.relative_to(sdk).as_posix(),recursive=False)
'''
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=SDK_ARCHIVE.encode(),capture_output=True,timeout=120)
assert q.returncode==0 and len(q.stdout)<64*1024*1024,'SDK archive transfer failed; no host79 build started'
sdk=q.stdout
source=(HERE/'wave-772ff7d-source.tar.gz').read_bytes()
assert hashlib.sha256(source).hexdigest()=='db99b188018fb08a05d853731f26e9393d90b4871c815c52a7ae6803524902e1'
cfg=dict(host='90.90.93.79',bs=256,root='/root/deepep-build-validation/ep16-wave-clockfix-772ff7d-host79-bs256-v1',sdk='/root/deepep-build-validation/ep16-wave-clockfix-772ff7d-host79-bs256-v1/sdk',cann='/usr/local/Ascend/cann-9.2.T101',python='/root/miniforge3/envs/py311_luya/bin/python',third_party='/root/deepep-build-validation/ep16-2x8p-c93976d418b9-host79-v1/source/third-party',wave_revision='772ff7dc3e27a74a094161e022db32b5b3cc6ed0',baseline_revision='a58af67c438e689ee9de3e3348a3c2e519513834')
BOOT=r'''
import base64,hashlib,io,json,os,sys,tarfile
from pathlib import Path
root=Path(CFG['root']);assert not root.exists(),'Private host79 attempt exists; inspect saved receipt without replay'
root.mkdir()
def extract(payload,dest):
 dest.mkdir()
 with tarfile.open(fileobj=io.BytesIO(payload),mode='r:gz') as archive:
  for member in archive:
   target=dest/member.name
   assert target.resolve().is_relative_to(dest.resolve()) and not target.exists()
   if member.isdir():target.mkdir(parents=True,exist_ok=True)
   else:
    assert member.isfile(),'Only regular archive files are admitted'
    target.parent.mkdir(parents=True,exist_ok=True)
    target.write_bytes(archive.extractfile(member).read())
    target.chmod(member.mode&0o777)
source=base64.b64decode(SOURCE);sdk=base64.b64decode(SDK)
assert hashlib.sha256(source).hexdigest()=='db99b188018fb08a05d853731f26e9393d90b4871c815c52a7ae6803524902e1'
extract(source,root/'wave-source');extract(sdk,root/'sdk')
assert hashlib.sha256((root/'sdk/lib/libshmem.so').read_bytes()).hexdigest()=='8c703e123bf3981836ee067d598a0957acca8a8d00e8ef7ef8783f08b5516cb8'
(root/'green-transfer-receipt.json').write_text(json.dumps(dict(device_launch=False,sdk_source_host='90.90.93.81',sdk_archive_sha256=hashlib.sha256(sdk).hexdigest(),source_archive_sha256=hashlib.sha256(source).hexdigest(),source_revision=CFG['wave_revision']),indent=2))
sys.argv=['prepare',json.dumps(CFG)]
'''
remote=(HERE/'remote_prepare_five_bench.py').read_text()
remote=remote.replace("for version in ('wave','baseline'):","for version in ('wave',):")
needle="  # Public symbol loading only; do not create Runtime, set an NPU, or allocate tensors."
assert needle in remote
remote=remote.replace(needle,"  (dest/'pytest-donor-dependencies.pth').write_text('/root/miniforge3/envs/ly/lib/python3.11/site-packages\\n')\n"+needle)
remote=remote.replace("probe+='print(\"CPU_IMPORT_PASS\")'","probe+='import pytest; print(\"CPU_IMPORT_PASS\")'")
needle=" # Keep baseline production files intact."
assert needle in remote
remote=remote.replace(needle," state['runtimes']['baseline']=json.loads(Path('/root/deepep-build-validation/ep16-five-bench-f2d2240-host79-bs256-v1/prepare-receipt.json').read_text())['runtimes']['baseline']\n"+needle)
code='CFG='+repr(cfg)+'\nSOURCE='+repr(base64.b64encode(source).decode())+'\nSDK='+repr(base64.b64encode(sdk).decode())+'\n'+BOOT+'\n'+remote
q=subprocess.run([*find_ssh('90.90.93.79'),'python3 -'],input=code,capture_output=True,text=True,timeout=1800)
Path('clockfix-host79-prepare.stdout.log').write_text(q.stdout);Path('clockfix-host79-prepare.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Private host79 preparation incomplete; inspect saved receipt without replay'
d=json.loads(q.stdout);assert d['status']=='PREPARED' and not d['device_launch']
print(json.dumps(d,separators=(',',':')))
