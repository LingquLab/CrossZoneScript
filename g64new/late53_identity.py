"""Bind later host-only diagnostics to the completed clean late53 OFF build receipt."""
import base64,json,re
from artifact_identity import artifact_sha256
REVISION='53c361ce894d20aa1738cc6468010ccb9c98ba10'

def expected_products(evidence,base,requested=None):
    identity=json.loads((evidence/'late53-off-build.json').read_text())
    build=identity['build'];assert identity['revision']==REVISION and build==base+'/late53/off'
    paths=[build+'/alltoall_verify',build+'/install/lib/libtilexr-collectives.so',build+'/install/lib/tilexr/kernels/tilexr_alltoall_a5_kernel.o']
    raw=(evidence/'late53-OFF-hash-control.out').read_bytes()
    rows=json.loads(raw.rsplit(b'__G64_FANOUT_JSON__',1)[1])
    assert len(rows)==8 and {r['index'] for r in rows}==set(range(8)) and all(r['code']==0 for r in rows)
    digests=[[artifact_sha256(base64.b64decode(r['stdout']).decode(),p) for p in paths] for r in rows]
    assert all(d==digests[0] for d in digests)
    if requested is not None:assert requested==digests[0],'build-result artifact pins do not match clean-build receipt'
    assert digests[0][1]!='8e77b919e0bfd822cab2200aacf438042a362197ea17cdd75ff7c31dee1d32d6'
    assert digests[0][2]!='a878dac51d4dc76d3117802b267786f40ebb3c0aae0f5dc6af5c84538ae753a9'
    return identity,paths,digests[0]
