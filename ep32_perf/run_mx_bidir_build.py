"""Resume unstarted validation from twelve exact Git files over a verified a482 snapshot."""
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
    new = '622c8adf1e33864bc9fcbd6ee32d6957fbba9b5d'
    cache = pathlib.Path('D:/qma482-6473-v1/source')
    def git(*args):
        return subprocess.check_output(['git', *args], cwd=cache)
    probe = subprocess.run(['git','cat-file','-e',new+'^{commit}'],cwd=cache,capture_output=True)
    if probe.returncode:
        fetch = subprocess.run(['git','fetch','origin','codex/ubx-quant-mte-ablation'],cwd=cache,capture_output=True,text=True,timeout=180)
        assert fetch.returncode == 0, 'Candidate fetch failed: '+fetch.stderr[-400:]
    assert git('rev-parse', new).decode().strip() == new
    files = ['src/ep/CMakeLists.txt', 'src/ep/kernels/QUANT_MTE_ABLATION.md',
             'src/ep/kernels/tilexr_ep_ablation_int8.h', 'src/ep/kernels/tilexr_ep_quant_mte_ablation.cpp',
             'src/ep/kernels/tilexr_ep_quant_mte_ablation_host.cpp', 'src/comm/tilexr_comm.cpp',
             'src/ep/kernels/tilexr_ep_quant_only.cpp','src/ep/kernels/tilexr_ep_quant_only_abi.h','src/ep/kernels/tilexr_ep_quant_only_host.cpp','src/ep/kernels/tilexr_ep_mte_only.cpp','src/ep/kernels/tilexr_ep_mte_only_abi.h','src/ep/kernels/tilexr_ep_mte_only_host.cpp','src/ep/kernels/tilexr_ep_quant_mte_bidirectional_host.h']
    changes = git('diff', '--name-only', base, new).decode().splitlines()
    assert set(changes) <= set(files), 'Published candidate changed files outside the twelve-file experiment'
    def links(revision):
        return [line for line in git('ls-tree', '-r', revision).decode().splitlines() if line.startswith('160000 ')]
    assert links(base) == links(new)
    prior='380776eb914bfc3207ec873b9516b784188acc3b'
    assert set(git('diff','--name-only',prior,new).decode().splitlines()) == {'src/ep/CMakeLists.txt','src/ep/kernels/tilexr_ep_quant_mte_ablation.cpp','src/ep/kernels/QUANT_MTE_ABLATION.md','src/ep/kernels/tilexr_ep_quant_mte_ablation_host.cpp','src/ep/kernels/tilexr_ep_quant_mte_bidirectional_host.h'}
    assert git('rev-parse','dbefa4a4a7e6633bd4d5f2914835f6f39968d8c7:src/ep/kernels/tilexr_ep_ablation_int8.h')==git('rev-parse',new+':src/ep/kernels/tilexr_ep_ablation_int8.h')
    manifest = {'source_base_sha': base, 'sha': new, 'kernel_unchanged': False,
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
    source = pathlib.Path(__file__).with_name('mx_bidir_build_remote.py').read_text()
    code = ('import base64\nDELTA_SHA256=' + repr(hashlib.sha256(data).hexdigest()) +
            '\nDELTA_ARCHIVE_BYTES=base64.b64decode(' + repr(base64.b64encode(data).decode()) + ')\n' + source)
    helper = runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
    pre = list(helper['PRE']) + ['-o', 'UserKnownHostsFile=' + str(pathlib.Path('newpair-known-hosts').resolve()),
        '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=10']
    p = subprocess.run(pre + ['root@90.90.93.81', '/usr/bin/python3 -'], input=code,
                       capture_output=True, text=True, timeout=3200)
    pathlib.Path('mx-bidir-622c-build.transport.log').write_text(p.stdout + p.stderr)
    assert p.returncode == 0, 'Build stopped; inspect saved receipt before any retry: '+p.stderr[-1800:]
    result = json.loads(p.stdout.splitlines()[-1])
    pathlib.Path('mx-bidir-622c-build-result.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result))


if __name__ == '__main__':
    main()
