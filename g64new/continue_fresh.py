"""Preserve the colliding old directory and continue in a new build namespace."""
from connection import *
import sys
assert args['versions']=={'physicalfix-recovery01':'287edf058f2941e56022a435a21b49ecc74e188d'}
assert args['profiles']==['OFF'] and args.get('reuse_setup') is True
for log in sorted(evidence.glob('physicalfix-recovery01-git.log')):
 print(json.dumps(dict(saved_git_error=log.name,tail=log.read_text(errors='replace')[-1800:])),flush=True)
network=json.loads((evidence/'runtime-network.json').read_text())
assert (evidence/'mpi-command.txt').is_file()
args['nic']=network['nic']
path=evidence/'recovery01-args.json';path.write_text(json.dumps(args))
subprocess.run([sys.executable,str(Path(__file__).parent/'prepare.py'),'--args-file',str(path)],check=True)
