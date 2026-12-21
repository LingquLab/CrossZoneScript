"""Build only an independent diagnostic host driver; preserve original artifacts."""
from connection import *
from control_fanout import fanout
from artifact_identity import artifact_sha256
import base64,hashlib,io,tarfile,sys
active=json.loads((evidence/'routeb992-off-build.json').read_text());assert active['revision']=='b992bc808120cbd175594f38a5184a133be83938'
build=active['build'];source=active['source'];assert build.startswith(base+'/') and source.startswith(base+'/')
src=base+'/diagnostics/grouproutes-v1'
identity='sha256sum '+build+'/alltoall_verify '+build+'/install/lib/libtilexr-collectives.so '+build+'/install/lib/tilexr/kernels/tilexr_alltoall_a5_kernel.o'
original_active=(evidence/'active-build.json').read_bytes()
before=fanout(identity,label='grouproutes-artifact-before')
expected=['fceb7def5947a2b1144d8b20b8854326db98fb4e12fa8da14b13336b24a83188','8e77b919e0bfd822cab2200aacf438042a362197ea17cdd75ff7c31dee1d32d6','a878dac51d4dc76d3117802b267786f40ebb3c0aae0f5dc6af5c84538ae753a9']
assert all([line.split()[0] for line in base64.b64decode(row['stdout']).decode().splitlines()[-3:]]==expected for row in before), 'b992 product artifact mismatch; no diagnostic launch'
package=io.BytesIO()
with tarfile.open(fileobj=package,mode='w:gz') as t:
 for name in ['alltoall_grouproutes.cpp','clock_pacing.h','group_route_plan.h']:t.add(Path(__file__).parent/name,arcname=name)
p=cloud(0,'test ! -e '+src+' && mkdir -p '+src+' && tar xzf - -C '+src,package.getvalue())
assert p.returncode==0,'diagnostic stage failed; no replay'
command='set -e; source /usr/local/Ascend/ascend-toolkit/set_env.sh; source '+source+'/scripts/common_env.sh; mpicxx -O3 -std=c++17 '+src+'/alltoall_grouproutes.cpp -I'+build+'/install/include -I$ASCEND_HOME_PATH/include -I$ASCEND_HOME_PATH/aarch64-linux/include -L'+build+'/install/lib -L$ASCEND_HOME_PATH/lib64 -L$ASCEND_HOME_PATH/aarch64-linux/lib64 -ltilexr-collectives -ltilexr-diagnostics -ltile-comm -lascendcl -lhccl -pthread -Wl,-rpath,'+build+'/install/lib -o '+src+'/alltoall_grouproutes-v1 > '+src+'/build.log 2>&1'
p=cloud(0,command,timeout=180);(evidence/'grouproutes-build.out').write_bytes(p.stdout);(evidence/'grouproutes-build.err').write_bytes(p.stderr)
if p.returncode:
 q=cloud(0,'tail -15 '+src+'/build.log');print(q.stdout.decode()[-2500:]);raise SystemExit(2)
p=cloud(0,'python3 -c '+shlex.quote("import base64;print('__MAINROUTES__'+base64.b64encode(open("+repr(src+'/alltoall_grouproutes-v1')+",'rb').read()).decode())"));assert p.returncode==0
binary=base64.b64decode(p.stdout.rsplit(b'__MAINROUTES__',1)[1])
fanout('test ! -e '+build+'/alltoall_grouproutes-v1 && cat > '+build+'/alltoall_grouproutes-v1 && chmod 700 '+build+'/alltoall_grouproutes-v1',binary,label='grouproutes-deploy')
hashes=fanout('sha256sum '+build+'/alltoall_grouproutes-v1',label='grouproutes-driver-hash')
assert all(artifact_sha256(base64.b64decode(row['stdout']).decode(),build+'/alltoall_grouproutes-v1')==hashlib.sha256(binary).hexdigest() for row in hashes)
after=fanout(identity,label='grouproutes-artifact-after')
assert all(base64.b64decode(a['stdout'])==base64.b64decode(b['stdout']) for a,b in zip(before,after)), 'original artifacts changed'
assert (evidence/'active-build.json').read_bytes()==original_active
print(json.dumps(dict(nodes=8,grouproutes_driver_sha256=hashlib.sha256(binary).hexdigest(),original_driver_lib_kernel_unchanged=True)),flush=True)
subprocess.run([sys.executable,str(Path(__file__).parent/'measure_grouproutes.py'),*sys.argv[1:]],check=True)


subprocess.run([sys.executable,str(Path(__file__).parent/'audit_grouproutes.py'),*sys.argv[1:]],check=True)
