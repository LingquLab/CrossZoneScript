"""Clean OFF W1 candidate build, preserving baseline identity and artifacts."""
from connection import *
from control_fanout import fanout
import sys,base64
assert args['versions']=={'mainbc27':'bc27e50b6f83de0835d829d90563520881e6eb6c'}
assert args['profiles']==['OFF','ON'] and args['activate_build'] is False
original=(evidence/'active-build.json').read_bytes()
baseline=json.loads(original)['build']
identity='sha256sum '+baseline+'/alltoall_verify '+baseline+'/install/lib/libtilexr-collectives.so '+baseline+'/install/lib/tilexr/kernels/tilexr_alltoall_a5_kernel.o'
before=fanout(identity,label='mainbc27-baseline-before')
network=json.loads((evidence/'runtime-network.json').read_text());args['nic']=network['nic']
path=evidence/'mainbc27-build-args.json';path.write_text(json.dumps(args))
subprocess.run([sys.executable,str(Path(__file__).parent/'prepare.py'),'--args-file',str(path)],check=True)
after=fanout(identity,label='mainbc27-baseline-after')
assert (evidence/'active-build.json').read_bytes()==original
assert all(base64.b64decode(a['stdout'])==base64.b64decode(b['stdout']) for a,b in zip(before,after))
print(json.dumps(dict(candidate_revision=args['versions']['mainbc27'],baseline_unchanged=True,active_baseline_unchanged=True,device_tests_launched=False)))
