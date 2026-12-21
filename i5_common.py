"""Fixed candidate and bounded two-hop transport for the I5 EP16 comparison."""
from pathlib import Path
import json
import shlex
import shutil
import tempfile
import combine_deploy_ep16 as deploy

REVISION='18067c49d70a7ac2f935b6a53dae01b326f8e8aa'
PREFERRED_HOSTS=tuple('7.248.102.'+str(n) for n in (61,62,63,64,60,59,58,57))
SDK_HASH='ce5567f8e3d117a7b443095f49a37917ebcc0450d4ceb094c0afed3b6619104b'
DESTINATION='/home/cyj/DeepGEMM-Ascend-i5-18067c49d70a-e8dd1c22'
MATRIX=((0,'plain',31200),(1,'plain',31300),(0,'d7',31400),(1,'d7',31500))
PREPARED=Path('i5-18067c4-ep16-prepared.json')
deploy.LOG=Path('i5-18067c4-commands.log')
deploy.REPORT=Path('i5-18067c4-deployment.json')


def prelude(**values):
    return ''.join(name+'='+repr(value)+'\n' for name,value in values.items())


def remote_program(host,program,marker,timeout):
    payload=('import sys\nsys.dont_write_bytecode=True\n'+program).encode('utf-8')
    loader='import sys;exec(sys.stdin.buffer.read(int(sys.stdin.buffer.readline())))'
    with tempfile.TemporaryFile() as packet:
        packet.write(str(len(payload)).encode('ascii')+b'\n'+payload);packet.seek(0)
        try:
            output=deploy.remote(shutil.which('ssh'),host,'python3 -c '+shlex.quote(loader),timeout,packet)
        except deploy.StepFailure as error:
            return {'host':host,'status':'BLOCKED','reason':str(error)}
    rows=[json.loads(line[len(marker):]) for line in output.splitlines() if line.startswith(marker)]
    if len(rows)!=1 or rows[0].get('host')!=host:
        return {'host':host,'status':'BLOCKED','reason':'REMOTE_REPORT_BINDING_FAILED'}
    return rows[0]
