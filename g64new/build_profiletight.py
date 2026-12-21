"""Build only an independent diagnostic host driver; preserve original artifacts."""
from connection import *
from control_fanout import fanout
import base64,hashlib,io,tarfile,sys
active=json.loads((evidence/'mainbc27-on-build.json').read_text());assert active['revision']=='bc27e50b6f83de0835d829d90563520881e6eb6c'
build=active['build'];source=active['source'];assert build.startswith(base+'/') and source.startswith(base+'/')
sdk=evidence/'sdk'
assert subprocess.check_output(['git','-C',str(sdk),'rev-parse','HEAD'],text=True).strip()=='08a18780ee0c9453878b1f4d2a29dfaf6c3f9216'
sys.path.insert(0,str(sdk/'tools/profiling/python'))
from tilexr_profiling.manifest import mapping_fingerprint
assert mapping_fingerprint(evidence/'mainbc27.mapping.json')=='6df351b52935208dfcab00a899a8fe19847a21ed59054dd2005c392ede421476'
for case in args['cases']:
 assert case['mode']=='profile' and case['send_window']==1 and case['primary_1024']==768 and case['split_copy']==0
 assert case['first_gap_us']==800 and case['gap_us']==1450 and case['iterations']==3
print(json.dumps(dict(library_revision=active['revision'],analyzer_revision='08a18780ee0c9453878b1f4d2a29dfaf6c3f9216',skew_revision='683decec47eddb8f1632155e78695743b6c7fa46',mapping_fingerprint=mapping_fingerprint(evidence/'mainbc27.mapping.json'))),flush=True)
src=base+'/diagnostics/profiletight-v1'
identity='sha256sum '+build+'/alltoall_verify '+build+'/install/lib/libtilexr-collectives.so '+build+'/install/lib/tilexr/kernels/tilexr_alltoall_a5_kernel.o'
before=fanout(identity,label='profiletight-artifact-before')
package=io.BytesIO()
with tarfile.open(fileobj=package,mode='w:gz') as t:
 for name in ['alltoall_profiletight.cpp','clock_pacing_profile.h']:t.add(Path(__file__).parent/name,arcname=name)
p=cloud(0,'test ! -e '+src+' && mkdir -p '+src+' && tar xzf - -C '+src,package.getvalue())
assert p.returncode==0,'diagnostic stage failed; no replay'
command='set -e; source /usr/local/Ascend/ascend-toolkit/set_env.sh; source '+source+'/scripts/common_env.sh; mpicxx -O3 -std=c++17 '+src+'/alltoall_profiletight.cpp -I'+build+'/install/include -I$ASCEND_HOME_PATH/include -I$ASCEND_HOME_PATH/aarch64-linux/include -L'+build+'/install/lib -L$ASCEND_HOME_PATH/lib64 -L$ASCEND_HOME_PATH/aarch64-linux/lib64 -ltilexr-collectives -ltilexr-diagnostics -ltile-comm -lascendcl -lhccl -pthread -Wl,-rpath,'+build+'/install/lib -o '+src+'/alltoall_profiletight-v1 > '+src+'/build.log 2>&1'
p=cloud(0,command,timeout=180);(evidence/'profiletight-build.out').write_bytes(p.stdout);(evidence/'profiletight-build.err').write_bytes(p.stderr)
if p.returncode:
 q=cloud(0,'tail -15 '+src+'/build.log');print(q.stdout.decode()[-2500:]);raise SystemExit(2)
p=cloud(0,'python3 -c '+shlex.quote("import base64;print('__PROFILE__'+base64.b64encode(open("+repr(src+'/alltoall_profiletight-v1')+",'rb').read()).decode())"));assert p.returncode==0
binary=base64.b64decode(p.stdout.rsplit(b'__PROFILE__',1)[1])
fanout('test ! -e '+build+'/alltoall_profiletight-v1 && cat > '+build+'/alltoall_profiletight-v1 && chmod 700 '+build+'/alltoall_profiletight-v1',binary,label='profiletight-deploy')
after=fanout(identity,label='profiletight-artifact-after')
assert all(base64.b64decode(a['stdout'])==base64.b64decode(b['stdout']) for a,b in zip(before,after)), 'original artifacts changed'
print(json.dumps(dict(profiletight_driver_sha256=hashlib.sha256(binary).hexdigest(),original_driver_lib_kernel_unchanged=True)),flush=True)
subprocess.run([sys.executable,str(Path(__file__).parent/'measure.py'),*sys.argv[1:]],check=True)

subprocess.run([sys.executable,str(Path(__file__).parent/'persist_tight_profiles.py'),*sys.argv[1:]],check=True)
