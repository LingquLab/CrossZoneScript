"""Read-only identity recovery; run only unstarted checks after exact identity proof."""
from connection import *
from control_fanout import fanout
from artifact_identity import artifact_sha256
import base64,hashlib,sys
active=json.loads((evidence/'routeb992-off-build.json').read_text())
assert active['revision']==args['expected_revision']=='b992bc808120cbd175594f38a5184a133be83938'
assert args['build_identity']=='routeb992-off-build.json'
build=active['build'];assert build==base+'/routeb992/off'
original_active=(evidence/'active-build.json').read_bytes()
src=base+'/diagnostics/grouproutes-v1'
source_files=['alltoall_grouproutes.cpp','group_route_plan.h','clock_pacing.h']
paths=[src+'/'+name for name in source_files]+[src+'/alltoall_grouproutes-v1']
p=cloud(0,'sha256sum '+shlex.join(paths),timeout=30)
(evidence/'grouproutes-recovery-source.out').write_bytes(p.stdout);(evidence/'grouproutes-recovery-source.err').write_bytes(p.stderr)
assert p.returncode==0,'source artifact read failed'
source_text=p.stdout.decode()
for name,path in zip(source_files,paths):
    assert artifact_sha256(source_text,path)==hashlib.sha256((Path(__file__).parent/name).read_bytes()).hexdigest(),'diagnostic source changed'
expected_driver=artifact_sha256(source_text,paths[-1]);driver_path=build+'/alltoall_grouproutes-v1'
saved=[]
for index in range(8):
    raw=(evidence/('grouproutes-driver-hash-'+str(index)+'.out')).read_bytes();decoded=raw.decode()
    digest=artifact_sha256(decoded,driver_path)
    saved.append(dict(index=index,sha256=digest,first_token_is_digest=bool(raw.split()) and raw.split()[0]==digest.encode(),stdout_lines=len(decoded.splitlines())))
print(json.dumps(dict(stage='saved_driver_hash_diagnosis',compiled_driver_sha256=expected_driver,saved=saved)),flush=True)
assert all(row['sha256']==expected_driver for row in saved),'saved deployed driver mismatch; stop, no rebuild or test'
assert any(not row['first_token_is_digest'] for row in saved),'first-token parsing failure not established; stop for further diagnosis'
products=[build+'/alltoall_verify',build+'/install/lib/libtilexr-collectives.so',build+'/install/lib/tilexr/kernels/tilexr_alltoall_a5_kernel.o']
expected_products=['fceb7def5947a2b1144d8b20b8854326db98fb4e12fa8da14b13336b24a83188','8e77b919e0bfd822cab2200aacf438042a362197ea17cdd75ff7c31dee1d32d6','a878dac51d4dc76d3117802b267786f40ebb3c0aae0f5dc6af5c84538ae753a9']
rows=fanout('sha256sum '+shlex.join([driver_path,*products]),timeout=30,label='grouproutes-recovery-identities')
for row in rows:
    output=base64.b64decode(row['stdout']).decode()
    assert artifact_sha256(output,driver_path)==expected_driver,'current driver mismatch; no test'
    assert [artifact_sha256(output,path) for path in products]==expected_products,'current b992 Host/kernel mismatch; no test'
assert (evidence/'active-build.json').read_bytes()==original_active
for case in args['cases']:
    assert not (evidence/'cases'/(case['label']+'-config.json')).exists(),'prior measurement evidence exists; do not replay'
result=dict(grouproutes_driver_sha256=expected_driver,nodes=8,driver_matches_compiled_source_artifact=True,product_driver_lib_kernel_unchanged=True,active_baseline_unchanged=True,diagnosis='saved stdout contained prefix before the exact sha256sum line; first-token parser was wrong',recompiled=False,redeployed=False)
(evidence/'grouproutes-identity-recovery.json').write_text(json.dumps(result,indent=2));print(json.dumps(result),flush=True)
subprocess.run([sys.executable,str(Path(__file__).parent/'measure_grouproutes.py'),*sys.argv[1:]],check=True)
subprocess.run([sys.executable,str(Path(__file__).parent/'audit_grouproutes.py'),*sys.argv[1:]],check=True)
