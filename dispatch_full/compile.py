import json
from pathlib import Path
from auth import run_jump

node_code=(Path(__file__).parent/'node_compile.py').read_text()
compile(node_code,'dispatch-node-compile','exec')
remote=r'''import concurrent.futures,json,shlex,subprocess
code=NODE_CODE
def run(suffix):
 host='7.248.102.'+str(suffix)
 cmd='docker exec megamoe_hzy_p257 /usr/local/python3.12.13/bin/python3 -c '+shlex.quote(code)
 p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','root@'+host,cmd],capture_output=True,text=True,timeout=430)
 if p.returncode:return dict(host=host,status='COMPILE_FAILED',exit=p.returncode,error=p.stderr[-2400:])
 return dict(host=host,compiled=json.loads(p.stdout.splitlines()[-1]))
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(run,[61,62]))
print(json.dumps(dict(npu_started=False,hosts=rows)))
'''.replace('NODE_CODE',repr(node_code))
compile(remote,'dispatch-compile-coordinator','exec')
result=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=460))
Path('dispatch-full-compile-result.json').write_text(json.dumps(result,indent=2))
assert all(r.get('compiled',{}).get('status')=='CPU_RUNTIME_AND_DEVICE_COMPILE_PASS' for r in result['hosts']),json.dumps(result)
print(json.dumps(result))
