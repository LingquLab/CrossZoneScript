"""Scoped transport and immutable inputs for this session's EP16 rerun."""
from pathlib import Path
import json
import shlex
import shutil
import tempfile
import combine_deploy_ep16 as deploy

REVISION = 'e562653e08e617d60de3538bc542fd0b25655206'
HOSTS = ('7.248.102.61', '7.248.102.62')
SDK_HASH = 'ce5567f8e3d117a7b443095f49a37917ebcc0450d4ceb094c0afed3b6619104b'
DESTINATIONS = {n: '/home/cyj/DeepGEMM-Ascend-' + REVISION[:12] + '-e8dd1c22-s' + str(n) for n in (8, 10, 12)}
MATRIX = ((8, 'plain'), (8, 'd7'), (8, 'd7-token'), (10, 'plain'), (10, 'd7'), (12, 'plain'), (12, 'd7'))
PREPARED = Path('ep16-e562653-prepared.json')


def remote_program(host, program, marker, timeout):
    payload = ('import sys\nsys.dont_write_bytecode=True\n' + program).encode('utf-8')
    loader = 'import sys;exec(sys.stdin.buffer.read(int(sys.stdin.buffer.readline())))'
    with tempfile.TemporaryFile() as packet:
        packet.write(str(len(payload)).encode('ascii') + b'\n' + payload)
        packet.seek(0)
        try:
            output = deploy.remote(shutil.which('ssh'), host, 'python3 -c ' + shlex.quote(loader), timeout, packet)
        except deploy.StepFailure as error:
            return {'host': host, 'status': 'BLOCKED', 'reason': str(error)}
    rows = [json.loads(line[len(marker):]) for line in output.splitlines() if line.startswith(marker)]
    if len(rows) != 1 or rows[0].get('host') != host:
        return {'host': host, 'status': 'BLOCKED', 'reason': 'REMOTE_REPORT_BINDING_FAILED'}
    return rows[0]


def prelude(**values):
    return ''.join(name + '=' + repr(value) + '\n' for name, value in values.items())
