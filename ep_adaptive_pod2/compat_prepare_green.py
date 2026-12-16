"""Copy GCC12 device headers green-to-green and complete CPU checks in POD2."""
import base64
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ep16_smoke"))
from auth import run_jump
folder = Path(__file__).resolve().parent
node64 = base64.b64encode((folder / "compat_prepare_node.py").read_bytes()).decode()
export = '''import io,json,subprocess,sys,tarfile
from pathlib import Path
r=subprocess.run(['g++','-E','-x','c++','-','-v'],input='',capture_output=True,text=True,timeout=10)
assert r.returncode==0
directories=[line.strip() for line in r.stderr.splitlines() if line.strip().startswith('/') and '/c++/12' in line]
assert directories and any((Path(p)/'type_traits').is_file() for p in directories)
contract=dict(source_host='7.248.102.57',source_compiler=subprocess.check_output(['g++','--version'],text=True).splitlines()[0],
 source_paths=directories,directories=['include'+str(i) for i in range(len(directories))])
with tarfile.open(fileobj=sys.stdout.buffer,mode='w|gz',dereference=True) as archive:
 for index,path in enumerate(directories):archive.add(path,arcname='include'+str(index))
 data=json.dumps(contract).encode();entry=tarfile.TarInfo('contract.json');entry.size=len(data);archive.addfile(entry,io.BytesIO(data))
'''
remote = '''import base64,concurrent.futures,hashlib,io,json,shlex,subprocess,tarfile
from pathlib import Path
node64=NODE64
export64=EXPORT64
stage=Path('/dev/shm/ep-adaptive-pod2-4abdd6b8-v1')
command='docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -'
exported=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.57',command],input=base64.b64decode(export64),capture_output=True,timeout=60)
assert exported.returncode==0,'Proven GCC12 header export failed'
payload=exported.stdout
with tarfile.open(fileobj=io.BytesIO(payload),mode='r:gz') as checked:
 assert all(not entry.issym() and not entry.islnk() for entry in checked),'Header archive must contain actual files only'
with (stage/'gcc12-device-headers-v4.tgz').open('xb') as out:out.write(payload)
def prepare(i):
 code="import base64;exec(base64.b64decode("+repr(node64)+"))"
 command='docker exec -i deepep_test_zzy /usr/local/python3.12.16/bin/python3 -c '+shlex.quote(code)+' '+str(i)
 result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(65+i),command],input=payload,capture_output=True,timeout=260)
 (stage/('compat-v4-node'+str(i)+'.stdout.log')).write_bytes(result.stdout)
 (stage/('compat-v4-node'+str(i)+'.stderr.log')).write_bytes(result.stderr)
 assert result.stdout.strip(),'No compatibility preflight receipt on host '+str(65+i)
 row=json.loads(result.stdout);row['remote_exit']=result.returncode
 return row
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:rows=list(pool.map(prepare,range(4)))
record=dict(nodes=rows,all_prepared=all(r['remote_exit']==0 and r['ready16'] and r['ready32'] for r in rows),
 npu_started=False,header_archive_sha256=hashlib.sha256(payload).hexdigest())
(stage/'prepared.json').write_text(json.dumps(record,indent=2))
print(json.dumps(record))
'''.replace("NODE64", repr(node64)).replace("EXPORT64", repr(base64.b64encode(export.encode()).decode()))
result = json.loads(run_jump("python3 -", input_data=remote.encode(), timeout=330))
destination = Path("D:/project/moegaMoePod/benchMark测试/ep-adaptive-pod2-20261216")
(destination / "prepared.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
print(json.dumps(result))
sys.exit(0 if result["all_prepared"] else 1)
