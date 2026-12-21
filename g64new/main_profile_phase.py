"""Pin SDK08, verify actual mapping, run OFF check, then ON profiles serially."""
from connection import *
import sys,hashlib
source=evidence/'sdk';source.mkdir(exist_ok=True);revision='08a18780ee0c9453878b1f4d2a29dfaf6c3f9216'
log=evidence/'sdk-stage.log'
def git(cmd):
 with log.open('ab') as f:p=subprocess.run([cmd[0],'-c','core.longpaths=true',*cmd[1:]],cwd=source,stdout=f,stderr=f,timeout=180)
 assert p.returncode==0,'SDK staging failed'
if not (source/'.git').exists():git(['git','init']);git(['git','remote','add','origin','https://github.com/LingquLab/TileXR.git'])
git(['git','fetch','--depth=1','origin',revision]);git(['git','checkout','--detach',revision])
assert subprocess.check_output(['git','rev-parse','HEAD'],cwd=source,text=True).strip()==revision
sys.path.insert(0,str(source/'tools/profiling/python'))
from tilexr_profiling.manifest import mapping_fingerprint
active=json.loads((evidence/'mainbc27-on-build.json').read_text())
assert active['revision']=='bc27e50b6f83de0835d829d90563520881e6eb6c'
p=cloud(0,'cat '+active['source']+'/src/collectives/kernels/tilexr_alltoall_a5.mapping.json')
assert p.returncode==0
raw=p.stdout[p.stdout.index(b'{'):];mapping=evidence/'mainbc27.mapping.json';mapping.write_bytes(raw)
assert mapping_fingerprint(mapping)==mapping_fingerprint(source/'src/collectives/kernels/tilexr_alltoall_a5.mapping.json')
print(json.dumps(dict(library_revision=active['revision'],analyzer_revision=revision,skew_tool_revision='683decec47eddb8f1632155e78695743b6c7fa46',mapping_fingerprint=mapping_fingerprint(mapping))),flush=True)
off=dict(args,build_identity='mainbc27-off-build.json',cases=args['off_cases'])
path=evidence/'main-off-check-args.json';path.write_text(json.dumps(off))
subprocess.run([sys.executable,str(Path(__file__).parent/'measure.py'),'--args-file',str(path)],check=True)
subprocess.run([sys.executable,str(Path(__file__).parent/'build_profile.py'),*sys.argv[1:]],check=True)
