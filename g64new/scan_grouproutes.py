"""Reuse the verified b992 OFF driver for serial fresh-case scans, without rebuilding."""
from connection import *
from control_fanout import fanout
from artifact_identity import artifact_sha256
import base64,sys
assert args['expected_revision']=='b992bc808120cbd175594f38a5184a133be83938'
assert args['build_identity']=='routeb992-off-build.json'
active=json.loads((evidence/args['build_identity']).read_text());assert active['revision']==args['expected_revision']
build=active['build'];assert build==base+'/routeb992/off'
original_active=(evidence/'active-build.json').read_bytes()
for case in args['cases']:
    assert case['mode']=='perf' and case['driver']=='alltoall_grouproutes-v1' and case['send_window']==1 and case['primary_1024']==768
    for item in case['scan_plan'].split(';'):
        label,window,first,gap,ratio,token=item.split(',')
        assert window=='1' and ratio=='768' and int(first)+3*int(gap)==5150
path=build+'/alltoall_grouproutes-v1'
rows=fanout('sha256sum '+shlex.quote(path),timeout=30,label=args['cases'][0]['label']+'-driver-identity')
digest='190708d40d62a87dc95330f01f7d42a0d6d8b431676755abacc485c41930a438'
assert all(artifact_sha256(base64.b64decode(row['stdout']).decode(),path)==digest for row in rows)
print(json.dumps(dict(grouproutes_driver_sha256=digest,nodes=8,recompiled=False,redeployed=False)),flush=True)
subprocess.run([sys.executable,str(Path(__file__).parent/'measure_grouproutes.py'),*sys.argv[1:]],check=True)
subprocess.run([sys.executable,str(Path(__file__).parent/'audit_grouproutes.py'),*sys.argv[1:]],check=True)
assert (evidence/'active-build.json').read_bytes()==original_active
