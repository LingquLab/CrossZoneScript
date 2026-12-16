"""Distribute pinned public sources and existing dependency headers over SSH."""
import base64
import concurrent.futures
import hashlib
import io
import json
from pathlib import Path
import shlex
import subprocess
import sys
import tarfile

node64 = '__NODE64__'
revision = '__REVISION__'
stage = Path('/dev/shm/ep32-urma-prepare-4abdd6b8-v1')
stage.mkdir(exist_ok=False)
source = sys.stdin.buffer.read()
(stage / 'source.tar').write_bytes(source)
export = '''from pathlib import Path
import sys,tarfile
base=Path('/dev/shm/ep16-send-4abdd6b8-v1-node0/src/third-party')
with tarfile.open(fileobj=sys.stdout.buffer,mode='w|gz',dereference=True) as archive:
 for name in ['deep-jit','magic_enum']:
  assert (base/name/'include').is_dir()
  archive.add(base/name/'include',arcname='third-party/'+name+'/include')
'''
r = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5',
                    'root@7.248.102.57', 'docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -'],
                   input=export.encode(), capture_output=True, timeout=90)
assert r.returncode == 0, 'Existing dependency header export failed'
bundle = io.BytesIO()
with tarfile.open(fileobj=bundle, mode='w:gz') as output:
    for data, mode in [(source, 'r:'), (r.stdout, 'r:gz')]:
        with tarfile.open(fileobj=io.BytesIO(data), mode=mode) as archive:
            for member in archive:
                output.addfile(member, archive.extractfile(member) if member.isfile() else None)
payload = bundle.getvalue()
(stage / 'bundle.tgz').write_bytes(payload)


def prepare(index):
    wrapper = 'import base64;exec(base64.b64decode(' + repr(node64) + '))'
    command = ('docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -c ' +
               shlex.quote(wrapper) + ' ' + str(index) + ' ' + revision)
    response = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=5',
                               'root@7.248.102.' + str(57 + index), command],
                              input=payload, capture_output=True, timeout=760)
    (stage / ('node%d.stdout.log' % index)).write_bytes(response.stdout)
    (stage / ('node%d.stderr.log' % index)).write_bytes(response.stderr)
    try:
        row = json.loads(response.stdout)
    except (ValueError, UnicodeError):
        row = dict(node=index, status='MISSING_RECEIPT')
    row['remote_exit'] = response.returncode
    return row


with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    nodes = list(pool.map(prepare, range(4)))
result = dict(nodes=nodes, npu_started=False, revision=revision,
              bundle_sha256=hashlib.sha256(payload).hexdigest(),
              all_prepared=all(n.get('status') == 'PREPARED' and n['remote_exit'] == 0 for n in nodes))
(stage / 'result.json').write_text(json.dumps(result, indent=2))
print(json.dumps(result))
