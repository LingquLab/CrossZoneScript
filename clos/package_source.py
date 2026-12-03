"""打包固定 TileXR commit 及其固定子模块，不包含工作区修改或私钥。"""

import hashlib
import io
import subprocess
import tarfile


def make_archive(repo, revision, evidence):
    def git(*args, timeout=240):
        result = subprocess.run(['git', '-C', str(repo), *args], capture_output=True, timeout=timeout)
        if result.returncode:
            raise RuntimeError('git_failed: ' + result.stderr.decode('utf-8', errors='replace')[-1200:])
        return result.stdout

    assert git('rev-parse', 'HEAD').decode().strip() == revision
    assert not git('status', '--porcelain'), 'source_checkout_not_clean'
    git('submodule', 'update', '--init', '--depth', '1', '3rdparty/spdlog', '3rdparty/picojson')
    dependencies = {}
    for name in ['spdlog', 'picojson']:
        path = '3rdparty/' + name
        expected = git('ls-tree', revision, path).decode().split()[2]
        actual = git('-C', str(repo / path), 'rev-parse', 'HEAD').decode().strip()
        assert actual == expected
        assert not git('-C', str(repo / path), 'status', '--porcelain')
        dependencies[name] = actual
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode='w:gz') as output:
        for prefix, archive in [('', git('archive', '--format=tar', revision))] + [
            ('3rdparty/' + name + '/', git('-C', str(repo / '3rdparty' / name), 'archive', '--format=tar', sha))
            for name, sha in dependencies.items()
        ]:
            with tarfile.open(fileobj=io.BytesIO(archive), mode='r:') as source:
                for member in source:
                    assert member.isfile() or member.isdir(), 'unsupported_source_entry'
                    stream = source.extractfile(member) if member.isfile() else None
                    member.name = prefix + member.name
                    output.addfile(member, stream)
    content = packed.getvalue()
    assert len(content) < 96 * 1024 * 1024, 'source_archive_too_large'
    digest = hashlib.sha256(content).hexdigest()
    (evidence / 'source.tar.gz').write_bytes(content)
    return content, {'source_archive_sha256': digest, 'submodule_revisions': dependencies}
