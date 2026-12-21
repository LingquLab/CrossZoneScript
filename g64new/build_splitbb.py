"""Clean OFF W1 candidate build, preserving baseline identity and artifacts."""
from connection import *
from control_fanout import fanout
import sys,base64
assert args['versions']=={'splitbb':'bbbaa44a8e6899e2c10d941706db616eedae7da8'}
assert args['profiles']==['OFF'] and args['activate_build'] is False
original=(evidence/'active-build.json').read_bytes()
baseline=json.loads((evidence/'mainbc27-off-build.json').read_text())['build']
identity='sha256sum '+baseline+'/alltoall_verify '+baseline+'/install/lib/libtilexr-collectives.so '+baseline+'/install/lib/tilexr/kernels/tilexr_alltoall_a5_kernel.o'
before=fanout(identity,label='splitbb-baseline-before')
network=json.loads((evidence/'runtime-network.json').read_text());args['nic']=network['nic']
path=evidence/'splitbb-build-args.json';path.write_text(json.dumps(args))
subprocess.run([sys.executable,str(Path(__file__).parent/'prepare.py'),'--args-file',str(path)],check=True)
after=fanout(identity,label='splitbb-baseline-after')
assert (evidence/'active-build.json').read_bytes()==original
assert all(base64.b64decode(a['stdout'])==base64.b64decode(b['stdout']) for a,b in zip(before,after))
print(json.dumps(dict(candidate_revision=args['versions']['splitbb'],baseline_unchanged=True,active_baseline_unchanged=True,device_tests_launched=False)))
