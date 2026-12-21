"""Compile only the independent diagnostic Host once, after the clean product build completes."""
from connection import *
from control_fanout import fanout
from artifact_identity import artifact_sha256
from late53_identity import expected_products,REVISION
import base64,hashlib,io,tarfile
assert args['expected_revision']==REVISION and args['build_identity']=='late53-off-build.json'
active,paths,expected=expected_products(evidence,base,args.get('expected_artifacts'))
build=active['build'];source=active['source'];assert source==base+'/late53/source'
record_path=evidence/'late53-driver.json';target=build+'/alltoall_late53-v1';src=base+'/diagnostics/late53-v1'
files=['alltoall_late53.cpp','clock_pacing.h','group_route_plan.h','catchup_budget.h']
sources={name:hashlib.sha256((Path(__file__).parent/name).read_bytes()).hexdigest() for name in files}
original_active=(evidence/'active-build.json').read_bytes()
def product_rows(label):
    rows=fanout('sha256sum '+shlex.join(paths),timeout=30,label=label)
    assert all([artifact_sha256(base64.b64decode(row['stdout']).decode(),p) for p in paths]==expected for row in rows),'clean late53 Host/kernel identity mismatch'
product_rows('late53-driver-product-before')
print(json.dumps(dict(library_revision=REVISION,build=build,product_sha256=expected,nodes=8,matching_completed_clean_build_receipt=True,product_rebuild=False)),flush=True)
reused=record_path.exists()
if reused:
    record=json.loads(record_path.read_text())
    assert record['revision']==REVISION and record['sources']==sources and record['product_sha256']==expected and record['target']==target,'existing driver identity differs; no rebuild'
    digest=record['driver_sha256']
else:
    package=io.BytesIO()
    with tarfile.open(fileobj=package,mode='w:gz') as archive:
        for name in files:archive.add(Path(__file__).parent/name,arcname=name)
    p=cloud(0,'test ! -e '+src+' && mkdir -p '+src+' && tar xzf - -C '+src,package.getvalue())
    assert p.returncode==0,'diagnostic directory already exists or staging failed; inspect, do not replay build'
    command='set -e; source /usr/local/Ascend/ascend-toolkit/set_env.sh; source '+source+'/scripts/common_env.sh; mpicxx -O3 -std=c++17 '+src+'/alltoall_late53.cpp -I'+build+'/install/include -I$ASCEND_HOME_PATH/include -I$ASCEND_HOME_PATH/aarch64-linux/include -L'+build+'/install/lib -L$ASCEND_HOME_PATH/lib64 -L$ASCEND_HOME_PATH/aarch64-linux/lib64 -ltilexr-collectives -ltilexr-diagnostics -ltile-comm -lascendcl -lhccl -pthread -Wl,-rpath,'+build+'/install/lib -o '+src+'/alltoall_late53-v1 > '+src+'/build.log 2>&1'
    p=cloud(0,command,timeout=180);(evidence/'late53-driver-build.out').write_bytes(p.stdout);(evidence/'late53-driver-build.err').write_bytes(p.stderr)
    if p.returncode:
        q=cloud(0,'tail -15 '+src+'/build.log');print(q.stdout.decode(errors='replace')[-2500:]);raise SystemExit(2)
    code="import base64;print('__LATE53_BINARY__'+base64.b64encode(open("+repr(src+'/alltoall_late53-v1')+",'rb').read()).decode())"
    p=cloud(0,'python3 -c '+shlex.quote(code));assert p.returncode==0
    binary=base64.b64decode(p.stdout.rsplit(b'__LATE53_BINARY__',1)[1]);digest=hashlib.sha256(binary).hexdigest()
    fanout('test ! -e '+target+' && cat > '+target+' && chmod 700 '+target,binary,label='late53-driver-deploy')
rows=fanout('sha256sum '+shlex.quote(target),timeout=30,label='late53-driver-identity')
assert all(artifact_sha256(base64.b64decode(row['stdout']).decode(),target)==digest for row in rows)
product_rows('late53-driver-product-after');assert (evidence/'active-build.json').read_bytes()==original_active
record=dict(revision=REVISION,target=target,driver_sha256=digest,product_sha256=expected,sources=sources,nodes=8)
if not reused:record_path.write_text(json.dumps(record,indent=2))
print(json.dumps(dict(late53_driver_sha256=digest,nodes=8,product_host_kernel_unchanged=True,active_baseline_unchanged=True,reused_completed_driver=reused,recompiled_product=False)),flush=True)
