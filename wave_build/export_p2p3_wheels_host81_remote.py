"""Package the already validated wheels and their common harness for .184."""
import hashlib,json,tarfile,zipfile
from pathlib import Path
base=Path('/root/deepep-build-validation')
root=base/'ep16-p2p3-portable-host184-export-v1'
assert not root.exists(),'Export exists; inspect saved manifest without repeating'
prior=json.loads((base/'ep16-wave-p2p3-clockv2-ab-host81-bs256-v2/ab-receipt.json').read_text())
assert prior['status']=='PASS' and all(x.get('active') is None for x in prior['cases'].values())
root.mkdir();manifest=dict(source_host='90.90.93.81',clock_protocol=2,native_rebuilt=False,runtimes={})
paths=[]
for label,name,rev,abi in [('p2','ep16-wave-p2-clockv2-build-af83277-host81-v1','af8327766fe15646ecb4fbf169c40ed353d04b27',3),('p3','ep16-wave-p3-clockv2-build-b9eaad1-host81-v1','b9eaad13e11e2f47f369e5e5ff8e216842ddd126',4)]:
 build=base/name;p=json.loads((build/'prepare-receipt.json').read_text())
 assert p['status']=='PREPARED' and p['revision']==rev and p['plan_abi']==abi
 wheels=list((build/'wheels').glob('*.whl'));assert len(wheels)==1;wheel=wheels[0]
 digest=hashlib.sha256(wheel.read_bytes()).hexdigest();assert digest==p['runtimes']['wave']['wheel_sha256']
 with zipfile.ZipFile(wheel) as z:info=json.loads(z.read('deep_ep/_build_info.json'))
 name='wheels/'+label+'/'+wheel.name;paths.append((wheel,name))
 manifest['runtimes'][label]=dict(revision=rev,plan_abi=abi,wheel=name,wheel_sha256=digest,framework=info['direct'],device_compiler_sha256=info.get('device_compiler_sha256'),sdk_sha256=p['runtimes']['wave']['sdk_lib_sha256'])
 if label=='p3':tests=Path(p['harness']).parents[1]
manifest['harness_sha256']={}
# Keep source/test files inside the green zone. This archive is never sent to blue.
for file in sorted(tests.rglob('*')):
 if not file.is_file() or file.is_symlink() or '__pycache__' in file.parts:continue
 relative='harness/tests/'+file.relative_to(tests).as_posix();paths.append((file,relative))
 if file.relative_to(tests).as_posix() in ['ubx/test_combine.py','ubx/wave_combine_fixture.py','elastic/test_ep_low_latency.py']:manifest['harness_sha256'][file.relative_to(tests).as_posix()]=hashlib.sha256(file.read_bytes()).hexdigest()
p=root/'manifest.json';p.write_text(json.dumps(manifest,indent=2));paths.append((p,'manifest.json'))
archive=root/'portable.tar.gz'
with tarfile.open(archive,'w:gz') as t:
 for source,name in paths:t.add(source,arcname=name,recursive=False)
assert archive.stat().st_size<512*1024*1024
print(json.dumps(dict(status='PREPARED',device_launch=False,archive=str(archive),bytes=archive.stat().st_size,sha256=hashlib.sha256(archive.read_bytes()).hexdigest()),separators=(',',':')))
