"""Stream the saved aligned all-to-all archive to the user's D drive."""
import hashlib,json,os,subprocess,time,zipfile
from pathlib import Path
from transport import find_ssh
assert os.name=='nt'
here=Path(__file__).resolve().parent
root='/root/deepep-build-validation/ubx-ep16-urma-topology-validation-b2fe7de-host81-v1'
pref=find_ssh('90.90.93.81')
p=subprocess.run([*pref,'cat > '+root+'/scripts/urma-alltoall-report.md'],input=(here/'urma-alltoall-report.md').read_bytes(),capture_output=True,timeout=30)
assert p.returncode==0
p=subprocess.run([*pref,'python3 -'],input=(here/'remote_export_alltoall.py').read_text(),capture_output=True,text=True,timeout=450)
Path('alltoall-export.stdout.log').write_text(p.stdout);Path('alltoall-export.stderr.log').write_text(p.stderr)
assert p.returncode==0,'Remote evidence packaging failed; no tests reexecuted'
meta=json.loads(p.stdout);assert meta['status']=='PACKAGED' and meta['cases']==40 and meta['sample_rows']==32000
base=Path('D:/work/UBX\u653b\u5173');base.mkdir(parents=True,exist_ok=True)
dest=base/'2026-12-07-EP16-alltoall-clock-b2fe7de'
if dest.exists():dest=base/('2026-12-07-EP16-alltoall-clock-b2fe7de-'+str(time.time_ns()))
dest.mkdir();archive=dest/'archive.zip'
with archive.open('xb') as output:
 p=subprocess.run([*pref,'cat '+meta['archive']],stdout=output,stderr=subprocess.PIPE,timeout=450)
assert p.returncode==0,'Archive transfer failed'
def digest(path):
 h=hashlib.sha256()
 with path.open('rb') as f:
  for block in iter(lambda:f.read(1048576),b''):h.update(block)
 return h.hexdigest()
assert archive.stat().st_size==meta['bytes'] and digest(archive)==meta['sha256']
with zipfile.ZipFile(archive) as z:
 assert z.testzip() is None
 for name in z.namelist():assert not Path(name).is_absolute() and '..' not in Path(name).parts
 z.extractall(dest)
manifest=json.loads((dest/'manifest.json').read_text(encoding='utf-8'))
for item in manifest['files']:assert digest(dest/item['file'])==item['sha256']
print(json.dumps(dict(status='SAVED_AND_VERIFIED',directory=str(dest),cases=40,sample_rows=32000,file_count=len(manifest['files'])+2,zip_sha256=meta['sha256'],device_launch=False,test_reexecuted=False),ensure_ascii=True,separators=(',',':')))
