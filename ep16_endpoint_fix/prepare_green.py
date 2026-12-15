import base64
import io
import json
from pathlib import Path
import shlex
import subprocess
import sys
import tarfile
import tempfile
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"ep16_smoke"))
from auth import run_jump

revision="06119310c538238df262411674b6ff2b75998699"
clone=Path(tempfile.mkdtemp(prefix="ep16-endpoint-fix-"))
r=subprocess.run(["git","-c","core.autocrlf=false","clone","--depth","1","--branch",
                  "feat/ep16-send-bench","https://github.com/WUHUastronaut/DeepGEMM-Ascend-public.git",str(clone)],
                 capture_output=True,timeout=120)
assert r.returncode==0,"candidate clone failed"
assert subprocess.check_output(["git","rev-parse","HEAD"],cwd=clone,text=True).strip()==revision
archive=subprocess.check_output(["git","-c","core.autocrlf=false","-c","core.eol=lf",
                                 "archive","--format=tar","HEAD"],cwd=clone)
with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
    assert b"\r" not in tar.extractfile("tests/ep16_send/compile.sh").read()
node=(Path(__file__).with_name("prepare_node.py")).read_bytes()
remote=r"""
import subprocess,shlex,json,concurrent.futures,sys
archive=sys.stdin.buffer.read()
NODE64=NODE_PLACEHOLDER
def query(i):
 command='docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -c '+shlex.quote("import base64;exec(base64.b64decode("+repr(NODE64)+"))")+' '+str(i)
 r=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.'+str(57+i),command],input=archive,capture_output=True,timeout=750)
 return json.loads(r.stdout) if r.returncode==0 else dict(node=i,exit=r.returncode,error=r.stderr.decode(errors='replace')[-500:])
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as p:print(json.dumps(list(p.map(query,[0,1]))))
"""
remote=remote.replace("NODE_PLACEHOLDER",repr(base64.b64encode(node).decode()))
wrapper="import base64;exec(base64.b64decode("+repr(base64.b64encode(remote.encode()).decode())+"))"
print(run_jump("python3 -c "+shlex.quote(wrapper),input_data=archive,timeout=800))
