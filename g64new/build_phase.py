"""Build only an independent diagnostic host driver; preserve original artifacts."""
from connection import *
from control_fanout import fanout
import base64,hashlib,io,tarfile,sys
active=json.loads((evidence/'splitbb-build.json').read_text());assert active['revision']=='bbbaa44a8e6899e2c10d941706db616eedae7da8'
build=active['build'];source=active['source'];assert build.startswith(base+'/') and source.startswith(base+'/')
src=base+'/diagnostics/phase-v1'
identity='sha256sum '+build+'/alltoall_verify '+build+'/install/lib/libtilexr-collectives.so '+build+'/install/lib/tilexr/kernels/tilexr_alltoall_a5_kernel.o'
before=fanout(identity,label='phase-artifact-before')
package=io.BytesIO()
with tarfile.open(fileobj=package,mode='w:gz') as t:
 for name in ['alltoall_phase.cpp','clock_pacing_entry.h','phase_trace.h','phase_rebase.h']:t.add(Path(__file__).parent/name,arcname=name)
p=cloud(0,'test ! -e '+src+' && mkdir -p '+src+' && tar xzf - -C '+src,package.getvalue())
assert p.returncode==0,'diagnostic stage failed; no replay'
command='set -e; source /usr/local/Ascend/ascend-toolkit/set_env.sh; source '+source+'/scripts/common_env.sh; mpicxx -O3 -std=c++17 '+src+'/alltoall_phase.cpp -I'+build+'/install/include -I$ASCEND_HOME_PATH/include -I$ASCEND_HOME_PATH/aarch64-linux/include -L'+build+'/install/lib -L$ASCEND_HOME_PATH/lib64 -L$ASCEND_HOME_PATH/aarch64-linux/lib64 -ltilexr-collectives -ltilexr-diagnostics -ltile-comm -lascendcl -lhccl -pthread -Wl,-rpath,'+build+'/install/lib -o '+src+'/alltoall_phase-v1 > '+src+'/build.log 2>&1'
p=cloud(0,command,timeout=180);(evidence/'phase-build.out').write_bytes(p.stdout);(evidence/'phase-build.err').write_bytes(p.stderr)
if p.returncode:
 q=cloud(0,'tail -15 '+src+'/build.log');print(q.stdout.decode()[-2500:]);raise SystemExit(2)
p=cloud(0,'python3 -c '+shlex.quote("import base64;print('__MAINROUTES__'+base64.b64encode(open("+repr(src+'/alltoall_phase-v1')+",'rb').read()).decode())"));assert p.returncode==0
binary=base64.b64decode(p.stdout.rsplit(b'__MAINROUTES__',1)[1])
fanout('test ! -e '+build+'/alltoall_phase-v1 && cat > '+build+'/alltoall_phase-v1 && chmod 700 '+build+'/alltoall_phase-v1',binary,label='phase-deploy')
after=fanout(identity,label='phase-artifact-after')
assert all(base64.b64decode(a['stdout'])==base64.b64decode(b['stdout']) for a,b in zip(before,after)), 'original artifacts changed'
deployed=fanout('sha256sum '+build+'/alltoall_phase-v1',label='phase-driver-identities')
assert all(base64.b64decode(row['stdout']).decode().splitlines()[-1].split()[0]==hashlib.sha256(binary).hexdigest() for row in deployed)
print(json.dumps(dict(phase_driver_sha256=hashlib.sha256(binary).hexdigest(),original_driver_lib_kernel_unchanged=True,nodes=8)),flush=True)
subprocess.run([sys.executable,str(Path(__file__).parent/'measure.py'),*sys.argv[1:]],check=True)

subprocess.run([sys.executable,str(Path(__file__).parent/'audit_phase.py'),*sys.argv[1:]],check=True)
