"""Read saved comm-init context and scoped listener state without tests."""
from connection import *
p=evidence/'cases/segments-r784-k10/rank0.log'
assert p.exists()
print(json.dumps(dict(rank0_init_tail=p.read_text(errors='replace').splitlines()[-28:])),flush=True)
network=json.loads((evidence/'runtime-network.json').read_text())
script=r'''
import subprocess,json,socket
ip=IP
rows=subprocess.check_output(['ss','-lntp'],text=True).splitlines()
selected=[line for line in rows if ':29661 ' in line or ':29600 ' in line]
probe=socket.socket();result={}
try:probe.bind((ip,29661));result['bind_test']='available'
except OSError as exc:result.update(bind_test='unavailable',errno=exc.errno,error=str(exc))
finally:probe.close()
result['listeners']=selected
print('__INIT_STATE__'+json.dumps(result))
'''.replace('IP',repr(network['rank0_ip']))
p=cloud(0,shlex.join(['python3','-c',script]),timeout=30)
(evidence/'init-state.out').write_bytes(p.stdout);(evidence/'init-state.err').write_bytes(p.stderr)
assert p.returncode==0
print(json.dumps(json.loads(p.stdout.decode().rsplit('__INIT_STATE__',1)[1])),flush=True)
