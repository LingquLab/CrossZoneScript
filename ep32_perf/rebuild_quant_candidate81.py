"""Build a pinned quant/MTE revision on host81, reusing verified green submodules."""
import hashlib
import io
import json
import os
import pathlib
import re
import runpy
import shlex
import subprocess
import tarfile


def main():
    here = pathlib.Path(__file__).resolve().parent
    arg_file = here.parent.parent / 'args.json'
    args = json.loads(arg_file.read_text())
    sha = args['sha']
    assert re.fullmatch('[0-9a-f]{40}', sha)
    old = 'a482452e0d3374bf935cb5786ac04123d7547e23'
    cached = pathlib.Path('D:/qma482-6473-v1/source')
    root = pathlib.Path('D:/qm' + sha[:8] + '-6473-v1')
    root.mkdir(exist_ok=False)
    source = root / 'source'
    state = {'status': 'PREPARING', 'sha': sha, 'commands': [], 'npu_launch': False}
    receipt = root / 'preparation-result.json'
    git = ['git', '-c', 'http.sslVerify=false', '-c', 'core.longpaths=true']

    def save():
        receipt.write_text(json.dumps(state, indent=2))

    def command(stage, argv, cwd, timeout=180):
        state['stage'] = stage
        save()
        with (root / (stage + '.log')).open('wb') as log:
            p = subprocess.run(argv, cwd=cwd, stdout=log, stderr=subprocess.STDOUT,
                               env=dict(os.environ, GIT_TERMINAL_PROMPT='0'), timeout=timeout)
        state['commands'].append({'stage': stage, 'exit_code': p.returncode})
        save()
        if p.returncode:
            raise RuntimeError(stage + ' exited ' + str(p.returncode))

    try:
        command('fetch', git + ['fetch', '--no-tags', 'origin', 'codex/ubx-quant-mte-ablation'], cached)
        command('candidate-on-branch', git + ['merge-base', '--is-ancestor', sha, 'FETCH_HEAD'], cached)
        def links(revision):
            text = subprocess.check_output(['git', 'ls-tree', '-r', revision], cwd=cached, text=True)
            return [line for line in text.splitlines() if line.startswith('160000 ')]
        assert links(old) == links(sha), 'Candidate changed dependency pins; do not reuse an unmatched cache'
        command('checkout', git + ['worktree', 'add', '--detach', str(source), sha], cached)
        assert subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=source, text=True).strip() == sha
        text = subprocess.check_output(['git', 'submodule', 'status', '--recursive'], cwd=cached, text=True)
        modules = []
        for line in text.splitlines():
            match = re.match(r'^ ([0-9a-f]{40}) (\S+)', line)
            assert match, 'Cached submodule is uninitialized or not pinned'
            modules.append({'sha': match.group(1), 'path': match.group(2)})
        assert len(modules) == 25
        command('tracked-clean', git + ['diff', '--exit-code', 'HEAD', '--'], source)
        manifest = {'repository': 'https://github.com/LingquLab/TileXR.git', 'sha': sha,
                    'submodules': modules, 'dependency_pins_unchanged_from': old,
                    'candidate_source_modified': False, 'checkout_zone': 'green-Windows'}
        archive = root / 'candidate-source.tar.gz'
        state['stage'] = 'archive'
        save()
        with tarfile.open(archive, 'w:gz') as out:
            repositories = [('', sha, source)] + [(x['path'] + '/', x['sha'], cached / x['path']) for x in modules]
            for prefix, revision, directory in repositories:
                data = subprocess.check_output(['git', 'archive', '--format=tar', revision], cwd=directory, timeout=180)
                with tarfile.open(fileobj=io.BytesIO(data), mode='r:') as src:
                    for member in src.getmembers():
                        member.name = 'source/' + prefix + member.name
                        out.addfile(member, src.extractfile(member) if member.isfile() else None)
            data = json.dumps(manifest, indent=2).encode()
            member = tarfile.TarInfo('source-manifest.json')
            member.size = len(data)
            out.addfile(member, io.BytesIO(data))
        data = archive.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        state.update(status='GREEN_SOURCE_READY', archive_sha256=digest, reused_submodule_count=len(modules))
        save()
    except Exception as exc:
        state.update(status='PREPARATION_FAILED', error=type(exc).__name__ + ': ' + str(exc)[:200])
        save()
        print(json.dumps(state))
        return

    remote = (here / 'quant_a482_build_remote.py').read_text()
    remote = remote.replace(old, sha).replace('quant-mte-a482452e0d33-v1', 'quant-mte-' + sha[:12] + '-v1')
    code = 'ARCHIVE_SHA256=' + repr(digest) + '\n' + remote
    shared = pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829')
    helper = runpy.run_path(str(shared / 'productfa10-performance-driver.py'))
    pre = list(helper['PRE']) + ['-o', 'UserKnownHostsFile=' + str(pathlib.Path('newpair-known-hosts').resolve()),
        '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=10']
    state.update(stage='host81-build', status='BUILD_RUNNING')
    save()
    p = subprocess.run(pre + ['root@90.90.93.81', '/usr/bin/python3 -c ' + shlex.quote(code)],
                       input=data, capture_output=True, timeout=1600)
    (root / 'transport.log').write_bytes(p.stdout + p.stderr)
    assert p.returncode == 0, 'Build driver failed; inspect receipt before any retry'
    result = json.loads(p.stdout.decode().splitlines()[-1])
    result['reused_submodule_count'] = len(modules)
    (root / 'build-result.json').write_text(json.dumps(result, indent=2))
    pathlib.Path('quant-' + sha[:12] + '-build81-result.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result))


if __name__ == '__main__':
    main()
