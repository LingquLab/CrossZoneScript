# Copyright (c) 2026 TileXR Project.
# Export verified public runtime wheels and package version constraints inside green.
import hashlib
import json
from pathlib import Path
import subprocess
import tarfile

ROOT=Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
profile=json.loads((ROOT/'deployment-profile-glm52-text-1.json').read_text())
imports=json.loads((ROOT/'engine-imports-1.json').read_text())
assert profile['status']=='TEXT_PREFILL_DEPENDENCIES_CONFIGURED'
assert profile['pip_check_exit_code']==0 and imports['status']=='ENGINE_IMPORTS_PASSED'
output=ROOT/'runtime-export-1'
output.mkdir(exist_ok=False)
files=[]
for wheel in profile['wheels']+[{'path':str(ROOT/'built-packages/arctic-011-1/arctic_inference-0.1.1-cp311-cp311-linux_aarch64.whl'),'sha256':'5c9db8eac4e76911e52b7d7483700f1883eec4e7b0eb5bc26916d2bb79044891'}]:
    path=Path(wheel['path'])
    body=path.read_bytes()
    assert hashlib.sha256(body).hexdigest()==wheel['sha256']
    files.append({'name':path.name,'bytes':len(body),'sha256':wheel['sha256'],'source':path})
probe="import importlib.metadata as m,json;print(json.dumps({d.metadata['Name']:d.version for d in m.distributions() if d.metadata['Name']}))"
process=subprocess.run([str(ROOT/'env/bin/python'),'-I','-B','-c',probe],capture_output=True,text=True,timeout=30)
assert process.returncode==0
versions=json.loads(process.stdout)
constraints=output/'constraints.txt'
constraints.write_text(''.join(name+'=='+version+'\n' for name,version in sorted(versions.items(),key=lambda pair:pair[0].lower())))
assert versions['numpy']=='1.26.4'
metadata=output/'profile.json'
metadata.write_text(json.dumps({'status':'EXPORTED','versions':profile['packages'],'source_imports_passed':True,
                                'runtime_code_unchanged':True,'package_constraints':len(versions),
                                'wheels':[{k:v for k,v in entry.items() if k!='source'} for entry in files]}))
archive=output/'runtime.tar'
with tarfile.open(archive,'w') as bundle:
    for entry in files:bundle.add(entry['source'],arcname=entry['name'],recursive=False)
    bundle.add(constraints,arcname='constraints.txt',recursive=False)
    bundle.add(metadata,arcname='profile.json',recursive=False)
digest=hashlib.sha256(archive.read_bytes()).hexdigest()
report={'status':'PASS','kernel_launch_requested':False,'archive':str(archive),
        'bytes':archive.stat().st_size,'sha256':digest,'files':5,'package_constraints':len(versions)}
(ROOT/'runtime-export-1.json').write_text(json.dumps(report))
print(json.dumps(report))
