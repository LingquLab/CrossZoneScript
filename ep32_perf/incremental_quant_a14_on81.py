"""Transfer a fixed two-file Git delta using cached dependencies; compile/run on green."""
import hashlib
import io
import json
import pathlib
import runpy
import shlex
import subprocess
import tarfile


def main():
    old = 'bdbaf8ceaf494dc6e30fa3211bc0968985a013ee'
    new = 'a14df59bd9ef435f021495e08fd18b8a796e4b8e'
    cache = pathlib.Path('D:/qma482-6473-v1/source')
    root = pathlib.Path('D:/qma14df59b-6473-v1')
    root.mkdir(exist_ok=False)
    with (root / 'fetch.log').open('wb') as log:
        p = subprocess.run(['git', '-c', 'http.sslVerify=false', 'fetch', '--no-tags', 'origin',
                            'codex/ubx-quant-mte-ablation'], cwd=cache, stdout=log, stderr=subprocess.STDOUT, timeout=180)
    assert p.returncode == 0, 'Candidate fetch failed; inspect saved log'
    def git(*args):
        return subprocess.check_output(['git', *args], cwd=cache, text=True).strip()
    assert git('rev-parse', new) == new
    def links(revision):
        return [line for line in git('ls-tree', '-r', revision).splitlines() if line.startswith('160000 ')]
    assert links(old) == links(new)
    kernel = 'src/ep/kernels/tilexr_ep_quant_mte_ablation.cpp'
    assert git('rev-parse', old + ':' + kernel) == git('rev-parse', new + ':' + kernel)
    paths = git('diff', '--name-only', old, new).splitlines()
    assert set(paths) == {'src/ep/kernels/QUANT_MTE_ABLATION.md', 'src/ep/kernels/tilexr_ep_quant_mte_ablation_host.cpp'}
    manifest = {'old_sha': old, 'sha': new, 'kernel_unchanged': True, 'dependency_pins_unchanged': True,
                'files': [{'path': name, 'old_blob': git('rev-parse', old + ':' + name),
                           'new_blob': git('rev-parse', new + ':' + name)} for name in paths]}
    data = subprocess.check_output(['git', 'archive', '--format=tar', new, '--', *paths], cwd=cache, timeout=60)
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode='w:gz') as archive:
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:') as source:
            for member in source.getmembers():
                if not member.isfile():
                    continue
                content = source.extractfile(member).read()
                member.name = 'source/' + member.name
                archive.addfile(member, io.BytesIO(content))
        encoded = json.dumps(manifest, indent=2).encode()
        item = tarfile.TarInfo('manifest.json')
        item.size = len(encoded)
        archive.addfile(item, io.BytesIO(encoded))
    data = output.getvalue()
    (root / 'published-delta.tar.gz').write_bytes(data)
    code = 'DELTA_SHA256=' + repr(hashlib.sha256(data).hexdigest()) + '\n' + pathlib.Path(__file__).with_name('quant_a14_incremental_remote.py').read_text()
    helper = runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
    pre = list(helper['PRE']) + ['-o', 'UserKnownHostsFile=' + str(pathlib.Path('newpair-known-hosts').resolve()),
        '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=10']
    p = subprocess.run(pre + ['root@90.90.93.81', '/usr/bin/python3 -c ' + shlex.quote(code)],
                       input=data, capture_output=True, timeout=1100)
    (root / 'transport.log').write_bytes(p.stdout + p.stderr)
    assert p.returncode == 0, 'Remote task interrupted; inspect result receipt before retry'
    result = json.loads(p.stdout.decode().splitlines()[-1])
    pathlib.Path('quant-a14-incremental-run81-result.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result))


if __name__ == '__main__':
    main()
