"""Read CPU verifier/setup failures on one representative A and B host."""
import json
import mixed_config as cfg
from prepare import WORK,jump

HOST=r'''import json,pathlib,subprocess
container='deepep_test_zzy';root=pathlib.Path(ROOT_VALUE)
commands=[('setup_only',['bash','-c','. /usr/local/Ascend/cann-9.3.0.P257/set_env.sh']),
 ('verify_via_setup',['bash','-c','. /usr/local/Ascend/cann-9.3.0.P257/set_env.sh >/dev/null 2>&1 && exec python3 -B '+str(root/'runtime/verify_server.py')]),
 ('verify_direct',['bash','-c','export ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.3.0.P257 ASCEND_TOOLKIT_HOME=/usr/local/Ascend/cann-9.3.0.P257; export LD_LIBRARY_PATH=/usr/local/Ascend/cann-9.3.0.P257/lib64:/usr/local/Ascend/cann-9.3.0.P257/tools/hcc/aarch64-target-linux-gnu/lib64:${LD_LIBRARY_PATH:-}; exec python3 -B '+str(root/'runtime/verify_server.py')])]
out=[]
for label,argv in commands:
 try:
  p=subprocess.run(['docker','exec',container,*argv],capture_output=True,text=True,timeout=160)
  out.append(dict(check=label,exit_code=p.returncode,stdout_tail=p.stdout[-2400:],stderr_tail=p.stderr[-2400:]))
 except subprocess.TimeoutExpired:out.append(dict(check=label,timeout=True))
print(json.dumps(out))
'''

if __name__=='__main__':
    host=HOST.replace('ROOT_VALUE',repr(cfg.ROOT))
    code='''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json,subprocess
def one(host):
 p=subprocess.run(['ssh','-T','-p',str(2222 if host.endswith('.53') else 22),'-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=HOST_CODE,capture_output=True,text=True,timeout=380)
 assert p.returncode==0,p.stderr[-1200:]
 return dict(host=host,checks=json.loads(p.stdout))
with ThreadPoolExecutor(max_workers=2) as pool:nodes=list(pool.map(one,['7.248.102.53','7.248.102.65']))
print(json.dumps(dict(read_only=True,test_relaunched=False,npu_initialized=False,observed_at_utc=datetime.now(timezone.utc).isoformat(),nodes=nodes)))
'''.replace('HOST_CODE',repr(host))
    result=jump(code,400)
    (WORK/'verifier-diagnostics.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result))
