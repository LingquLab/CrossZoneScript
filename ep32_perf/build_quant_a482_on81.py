"""Transfer the green-prepared pinned source to host81 and retain build evidence."""
import hashlib
import json
import pathlib
import runpy
import shlex
import subprocess
import time


def main():
    preparation_path = pathlib.Path('D:/qma482-6473-v1/prepare-result.json')
    deadline = time.monotonic() + 1800
    while True:
        try:
            preparation = json.loads(preparation_path.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            preparation = {'status': 'PREPARING'}
        if preparation['status'] != 'PREPARING':
            break
        assert time.monotonic() < deadline, 'Timed out waiting for green source preparation'
        time.sleep(5)
    if preparation['status'] != 'GREEN_SOURCE_READY':
        print(json.dumps({'status': 'BLOCKED_SOURCE_PREPARATION', 'sha': preparation.get('sha'),
                          'stage': preparation.get('stage'), 'first_errors': preparation.get('first_errors', []),
                          'npu_launch': False}))
        return
    assert preparation['status'] == 'GREEN_SOURCE_READY'
    assert preparation['sha'] == 'a482452e0d3374bf935cb5786ac04123d7547e23'
    data = pathlib.Path(preparation['archive']).read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    assert digest == preparation['archive_sha256']
    source = pathlib.Path(__file__).with_name('quant_a482_build_remote.py').read_text()
    code = 'ARCHIVE_SHA256=' + repr(digest) + '\n' + source
    shared = pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829')
    helper = runpy.run_path(str(shared / 'productfa10-performance-driver.py'))
    pre = list(helper['PRE']) + ['-o', 'UserKnownHostsFile=' + str(pathlib.Path('newpair-known-hosts').resolve()),
                               '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=10',
                               '-o', 'ServerAliveInterval=10']
    command = '/usr/bin/python3 -c ' + shlex.quote(code)
    process = subprocess.run(pre + ['root@90.90.93.81', command], input=data, capture_output=True, timeout=1600)
    pathlib.Path('quant-a482-build81.transport.log').write_bytes(process.stdout + process.stderr)
    assert process.returncode == 0, 'Remote build driver failed; inspect saved transport output'
    result = json.loads(process.stdout.decode().splitlines()[-1])
    pathlib.Path('quant-a482-build81-result.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result))


if __name__ == '__main__':
    main()
