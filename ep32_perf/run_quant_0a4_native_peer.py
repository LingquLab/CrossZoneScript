"""Resume unstarted validation from five exact Git files over a verified a482 snapshot."""
import base64
import hashlib
import io
import json
import pathlib
import runpy
import subprocess
import tarfile


def git_blob(data):
    return hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()


def main():
    base = 'a482452e0d3374bf935cb5786ac04123d7547e23'
    new = '0a4c7141082d7e2130dcb7616ed7110b2622d5d3'
    cache = pathlib.Path('D:/qma482-6473-v1/source')
    def git(*args):
        return subprocess.check_output(['git', *args], cwd=cache)
    subprocess.run(['git', 'fetch', 'origin', 'codex/ubx-quant-mte-ablation'], cwd=cache, check=True, capture_output=True)
    assert git('rev-parse', new).decode().strip() == new
    assert git('diff', '--name-only', 'ab1cb0a18209730bd1d9b6b04c93a9f5275e2322', new).decode().splitlines() == ['src/ep/kernels/tilexr_ep_quant_mte_ablation_host.cpp']
    files = ['src/ep/CMakeLists.txt', 'src/ep/kernels/QUANT_MTE_ABLATION.md',
             'src/ep/kernels/tilexr_ep_ablation_int8.h', 'src/ep/kernels/tilexr_ep_quant_mte_ablation.cpp',
             'src/ep/kernels/tilexr_ep_quant_mte_ablation_host.cpp']
    changes = git('diff', '--name-only', base, new).decode().splitlines()
    assert set(changes) <= set(files), 'Published candidate changed files outside the five-file experiment'
    def links(revision):
        return [line for line in git('ls-tree', '-r', revision).decode().splitlines() if line.startswith('160000 ')]
    assert links(base) == links(new)
    kernel = files[3]
    previous = 'bdbaf8ceaf494dc6e30fa3211bc0968985a013ee'
    assert git('rev-parse', previous + ':' + kernel) == git('rev-parse', new + ':' + kernel)
    manifest = {'source_base_sha': base, 'sha': new, 'kernel_unchanged': True,
                'dependency_pins_unchanged': True, 'full_change_set': changes, 'base_files': [], 'files': []}
    # Use the base Git archive's actual tracked snapshot membership. No generated
    # build files or unpacked dependency contents are relabelled as Git checkout.
    archive = git('archive', '--format=tar', base)
    with tarfile.open(fileobj=io.BytesIO(archive), mode='r:') as src:
        for member in src.getmembers():
            if member.name in files or not (member.isfile() or member.issym()):
                continue
            content = member.linkname.encode() if member.issym() else src.extractfile(member).read()
            manifest['base_files'].append({'path': member.name, 'blob': git_blob(content)})
    content_by_path = {}
    for path in files:
        content = git('show', new + ':' + path)
        expected = git('rev-parse', new + ':' + path).decode().strip()
        assert git_blob(content) == expected
        manifest['files'].append({'path': path, 'new_blob': expected,
                                  'sha256': hashlib.sha256(content).hexdigest()})
        content_by_path[path] = content
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode='w:gz') as dst:
        for path, content in content_by_path.items():
            member = tarfile.TarInfo('source/' + path)
            member.size = len(content)
            dst.addfile(member, io.BytesIO(content))
        encoded = json.dumps(manifest, indent=2).encode()
        member = tarfile.TarInfo('manifest.json')
        member.size = len(encoded)
        dst.addfile(member, io.BytesIO(encoded))
    data = output.getvalue()
    source = pathlib.Path(__file__).with_name('quant_native_peer_fix_remote.py').read_text()
    code = ('import base64\nDELTA_SHA256=' + repr(hashlib.sha256(data).hexdigest()) +
            '\nDELTA_ARCHIVE_BYTES=base64.b64decode(' + repr(base64.b64encode(data).decode()) + ')\n' + source)
    helper = runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
    pre = list(helper['PRE']) + ['-o', 'UserKnownHostsFile=' + str(pathlib.Path('newpair-known-hosts').resolve()),
        '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=10']
    p = subprocess.run(pre + ['root@90.90.93.81', '/usr/bin/python3 -'], input=code,
                       capture_output=True, text=True, timeout=1100)
    pathlib.Path('quant-0a4-native-peer.transport.log').write_text(p.stdout + p.stderr)
    assert p.returncode == 0, 'Recovery interrupted; inspect receipt before any further action'
    result = json.loads(p.stdout.splitlines()[-1])
    pathlib.Path('quant-0a4-native-peer-result.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result))


if __name__ == '__main__':
    main()
