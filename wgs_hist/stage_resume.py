"""Copy validated, immutable original build into one fresh attempt directory."""
import sys,os,hashlib,json,socket,shutil
from pathlib import Path
job='ma-job-4f641ec7-305a-4eee-9f78-2b663351d044'
assert any(job in v for k,v in os.environ.items() if 'JOB' in k)
base,dest=map(Path,sys.argv[1:3])
assert base.name=='wgs-history-2b900a3-20261223-095000' and dest.parent==base.parent
assert socket.gethostname()==sys.argv[3] and dest.name.startswith('wgs-recover-2b900a3-')
build=json.loads((base/'build.json').read_text())
assert build['revision']=='2b900a3e726f60ac988fd75095d6c1ad741ce64e'
digest=hashlib.sha256(json.dumps(build,sort_keys=True).encode()).hexdigest()
assert digest==sys.argv[4]
assert hashlib.sha256((base/'gate.py').read_bytes()).hexdigest()==sys.argv[5]
dest.mkdir(exist_ok=False)
for f in ('build.json','gate.py',*build['files_sha256']):
    assert Path(f).name==f
    shutil.copyfile(base/f,dest/f)
for f,h in build['files_sha256'].items():
    assert hashlib.sha256((dest/f).read_bytes()).hexdigest()==h
