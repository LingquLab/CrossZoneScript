"""Resume only the unstarted a14 remote phase using stdin rather than long argv."""
import base64
import hashlib
import io
import json
import pathlib
import runpy
import subprocess
import tarfile


def main():
    evidence = json.loads(pathlib.Path('quant-a14-interruption-read.json').read_text())
    assert evidence['remote']['root_exists'] is False
    assert evidence['remote']['receipt_exists'] is False
    assert evidence['remote']['owned_processes'] == []
    assert any('SyntaxError' in line for line in evidence['transport_tail'])
    staging = pathlib.Path('D:/qma14df59b-6473-v1')
    data = (staging / 'published-delta.tar.gz').read_bytes()
    with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
        manifest = json.load(archive.extractfile('manifest.json'))
    assert manifest['sha'] == 'a14df59bd9ef435f021495e08fd18b8a796e4b8e'
    assert manifest['old_sha'] == 'bdbaf8ceaf494dc6e30fa3211bc0968985a013ee'
    source = pathlib.Path(__file__).with_name('quant_a14_incremental_remote.py').read_text()
    code = ('import base64\nDELTA_SHA256=' + repr(hashlib.sha256(data).hexdigest()) +
            '\nDELTA_ARCHIVE_BYTES=base64.b64decode(' + repr(base64.b64encode(data).decode()) + ')\n' + source)
    helper = runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
    pre = list(helper['PRE']) + ['-o', 'UserKnownHostsFile=' + str(pathlib.Path('newpair-known-hosts').resolve()),
        '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=10']
    p = subprocess.run(pre + ['root@90.90.93.81', '/usr/bin/python3 -'], input=code,
                       capture_output=True, text=True, timeout=1100)
    (staging / 'stdin-resume.transport.log').write_text(p.stdout + p.stderr)
    assert p.returncode == 0, 'Remote continuation interrupted; inspect receipt before retry'
    result = json.loads(p.stdout.splitlines()[-1])
    pathlib.Path('quant-a14-incremental-run81-result.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result))


if __name__ == '__main__':
    main()
