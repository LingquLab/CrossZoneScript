"""Correct own deployed executable name without recompiling or device replay."""
from connection import *
from control_fanout import fanout
import base64,sys
active=json.loads((evidence/'mainbc27-off-build.json').read_text())
assert active['revision']=='bc27e50b6f83de0835d829d90563520881e6eb6c'
build=active['build'];assert build.startswith(base+'/')
code=r'''
from pathlib import Path
import hashlib,shutil,json,os
old=Path(OLD);new=Path(NEW)
assert old.is_file() and os.access(old,os.X_OK)
old_hash=hashlib.sha256(old.read_bytes()).hexdigest()
if new.exists():assert hashlib.sha256(new.read_bytes()).hexdigest()==old_hash
else:shutil.copy2(old,new)
assert os.access(new,os.X_OK)
print('__DRIVER_NAME__'+json.dumps(dict(old_sha256=old_hash,new_sha256=hashlib.sha256(new.read_bytes()).hexdigest())))
'''.replace('OLD',repr(build+'/alltoall_mainmainroutes-v1')).replace('NEW',repr(build+'/alltoall_mainroutes-v1'))
rows=fanout(shlex.join(['python3','-c',code]),timeout=30,label='mainroutes-name-recovery')
identities=[json.loads(base64.b64decode(row['stdout']).decode().rsplit('__DRIVER_NAME__',1)[1]) for row in rows]
assert len({r['old_sha256'] for r in identities})==1 and all(r['old_sha256']==r['new_sha256'] for r in identities)
(evidence/'mainroutes-name-recovery.json').write_text(json.dumps(identities,indent=2))
print(json.dumps(dict(driver_sha256=identities[0]['new_sha256'],nodes=8,recompiled=False,library_kernel_unchanged=True)),flush=True)
subprocess.run([sys.executable,str(Path(__file__).parent/'measure.py'),*sys.argv[1:]],check=True)
