"""Clean OFF W1 candidate build, preserving baseline identity and artifacts."""
from connection import *
from control_fanout import fanout
import sys,base64
assert args['versions']=={'routeb992':'b992bc808120cbd175594f38a5184a133be83938'}
assert args['profiles']==['OFF'] and args['activate_build'] is False
# One bounded current-job availability check. Do not stop or kill anything.
probe=r"""
import os,socket,subprocess,json,re
index=int(os.environ['MA_CURRENT_INSTANCE_NAME'].rsplit('worker-',1)[-1]);assert 0<=index<8
assert JOB in os.environ.get('VC_WORKER_HOSTS','') and socket.gethostname()==NAMES[index]
p=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=12)
health=[line.split('|')[3].strip() for line in p.stdout.splitlines() if 'Ascend950DT' in line and len(line.split('|'))>3]
idle=p.stdout.count('No running processes found in NPU')
print('__RESUME_READY__'+json.dumps(dict(index=index,hostname=socket.gethostname(),npu_code=p.returncode,health=health,idle_cards=idle)))
assert p.returncode==0 and len(health)==8 and all(x=='OK' for x in health) and idle==8,'resources unavailable; no build or device launch'
""".replace('JOB',repr(job)).replace('NAMES',repr(names))
ready=fanout(shlex.join(['python3','-c',probe]),timeout=30,label='routeb992-current-readiness')
rows=[json.loads(base64.b64decode(row['stdout']).decode().rsplit('__RESUME_READY__',1)[1]) for row in ready]
assert {row['index'] for row in rows}==set(range(8))
(evidence/'routeb992-current-readiness.json').write_text(json.dumps(rows,indent=2))
print(json.dumps(dict(current_job=job,all_64_cards_idle_and_healthy=True,nodes=rows)),flush=True)
original=(evidence/'active-build.json').read_bytes()
baseline=json.loads((evidence/'mainbc27-off-build.json').read_text())['build']
identity='sha256sum '+baseline+'/alltoall_verify '+baseline+'/install/lib/libtilexr-collectives.so '+baseline+'/install/lib/tilexr/kernels/tilexr_alltoall_a5_kernel.o'
before=fanout(identity,label='routeb992-baseline-before')
network=json.loads((evidence/'runtime-network.json').read_text());args['nic']=network['nic']
path=evidence/'routeb992-build-args.json';path.write_text(json.dumps(args))
subprocess.run([sys.executable,str(Path(__file__).parent/'prepare.py'),'--args-file',str(path)],check=True)
after=fanout(identity,label='routeb992-baseline-after')
assert (evidence/'active-build.json').read_bytes()==original
assert all(base64.b64decode(a['stdout'])==base64.b64decode(b['stdout']) for a,b in zip(before,after))
print(json.dumps(dict(candidate_revision=args['versions']['routeb992'],baseline_unchanged=True,active_baseline_unchanged=True,device_tests_launched=False)))
