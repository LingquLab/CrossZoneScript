"""仅复制已验证的稀疏源码/Host扩展；不导入Torch或初始化NPU。"""
import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import shutil
import sys
import tarfile

ROOT = Path('/home/cyj/combine32-compare')
SNAPSHOT = ROOT / 'pushonly1217-sparse433b607'
STAGE = ROOT / 'pod3abef6263-1218/transfer'
PIN = '433b607cfbc9563b37839cf27f98e1d993003941'
EXTENSION = 'deep_gemm/_C.cpython-312-aarch64-linux-gnu.so'
EXTENSION_SHA = '9c47095fda30729cdc631fa8eec7dfd433c1c6fa32176cebde491973a610f5cc'


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def verify_snapshot():
    manifest = json.loads((SNAPSHOT / 'ep32-build-source.json').read_text())
    assert manifest['original_revision'] == PIN and manifest['host_extension_rebuilt']
    assert manifest['push_only_diagnostic'] and manifest['combine_route_stride'] == 2
    assert manifest['extension_sha256'] == sha(SNAPSHOT / EXTENSION) == EXTENSION_SHA
    for key in ('kernel_sha256', 'host_source_sha256'):
        assert all(sha(SNAPSHOT / name) == digest for name, digest in manifest[key].items())
    return manifest


def pack():
    snapshot_manifest = verify_snapshot()
    files = {}
    for path in sorted(SNAPSHOT.rglob('*')):
        relative = path.relative_to(SNAPSHOT)
        # csrc/jit 和 deep_gemm/jit 是必需源码；只排除已知缓存和顶层构建产物。
        if any(part in ('.git', '__pycache__', '.pytest_cache') for part in relative.parts) or relative.parts[0] == 'build':
            continue
        assert not path.is_symlink(), 'SOURCE_SNAPSHOT_SYMLINK'
        if path.is_file() and path.suffix not in ('.pyc', '.o'):
            files[str(relative)] = dict(sha256=sha(path), bytes=path.stat().st_size, mode=path.stat().st_mode & 0o777)
    required = set(snapshot_manifest['kernel_sha256']) | set(snapshot_manifest['host_source_sha256']) | {EXTENSION, 'ep32-build-source.json'}
    assert required <= set(files), 'SOURCE_BUNDLE_OMITS_VERIFIED_FILES'
    total = sum(row['bytes'] for row in files.values())
    assert len(files) < 20000 and total < 512 * 1024**2
    manifest = dict(native_revision=PIN, extension_sha256=EXTENSION_SHA, files=files, expanded_bytes=total)
    encoded = (json.dumps(manifest, sort_keys=True, indent=2) + '\n').encode()
    archive, receipt = STAGE / 'sparse-source-v2.tar.gz', STAGE / 'bundle-receipt-v2.json'
    if archive.exists():
        saved = json.loads(receipt.read_text())
        assert sha(archive) == saved['sha256']
        with tarfile.open(archive, 'r:gz') as source:
            assert source.extractfile('snapshot-transfer-manifest.json').read() == encoded
        return saved
    temporary = archive.with_suffix('.gz.part')
    with tarfile.open(temporary, 'x:gz', compresslevel=1) as target:
        for name in files:
            target.add(SNAPSHOT / name, arcname=name, recursive=False)
        info = tarfile.TarInfo('snapshot-transfer-manifest.json'); info.size = len(encoded)
        target.addfile(info, io.BytesIO(encoded))
    temporary.rename(archive)
    saved = dict(stage='ABEF_SPARSE_TRANSFER_BUNDLE_READY', archive=str(archive), sha256=sha(archive),
                 bytes=archive.stat().st_size, files=len(files), expanded_bytes=total,
                 native_revision=PIN, extension_sha256=EXTENSION_SHA, new_npu_tests=0)
    receipt.write_text(json.dumps(saved, indent=2))
    return saved


def install(node, expected):
    migration = json.loads((ROOT / 'pod3-migration1217/migration-complete.json').read_text())
    assert migration['node'] == node and migration['working_root'] == '/home/cyj'
    baseline = json.loads((ROOT / 'pod3-migration1217/source-manifest.json').read_text())
    image = Path(baseline['shared_image'])
    assert all(sha(image / name) == digest for name, digest in baseline['image_identity_files'].items())
    archive = STAGE / 'received-source-v2.tar.gz'
    if archive.exists():
        assert sha(archive) == expected
        digest = hashlib.sha256()
        for chunk in iter(lambda: sys.stdin.buffer.read(1024 * 1024), b''):
            digest.update(chunk)
        assert digest.hexdigest() == expected
    else:
        temporary = archive.with_suffix('.gz.part')
        with temporary.open('xb') as destination:
            shutil.copyfileobj(sys.stdin.buffer, destination)
        assert sha(temporary) == expected
        temporary.rename(archive)
    assert not SNAPSHOT.is_symlink()
    with tarfile.open(archive, 'r:gz') as source:
        manifest = json.loads(source.extractfile('snapshot-transfer-manifest.json').read())
        assert manifest['native_revision'] == PIN and manifest['extension_sha256'] == EXTENSION_SHA
        entries = source.getmembers()
        assert len(entries) == len(manifest['files']) + 1
        assert {entry.name for entry in entries} == set(manifest['files']) | {'snapshot-transfer-manifest.json'}
        assert shutil.disk_usage(ROOT).free > manifest['expanded_bytes'] + 512 * 1024**2
        for entry in entries:
            name = PurePosixPath(entry.name)
            assert entry.isfile() and not name.is_absolute() and '..' not in name.parts
            if entry.name == 'snapshot-transfer-manifest.json':
                continue
            expected_file = manifest['files'][entry.name]
            assert entry.size == expected_file['bytes']
            path = SNAPSHOT / entry.name
            assert path.resolve().is_relative_to(SNAPSHOT) and not path.is_symlink()
            if path.exists():
                assert path.is_file() and sha(path) == expected_file['sha256'], 'EXISTING_SNAPSHOT_FILE_DIFFERS'
                continue
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(path.name + '.abef6263-part')
            with temporary.open('xb') as target, source.extractfile(entry) as data:
                shutil.copyfileobj(data, target)
            assert sha(temporary) == expected_file['sha256']
            temporary.chmod(expected_file['mode']); temporary.rename(path)
    verify_snapshot()
    saved = dict(stage='ABEF_SPARSE_SNAPSHOT_INSTALLED', node=node, source_node=59,
                 native_revision=PIN, extension_sha256=EXTENSION_SHA, bundle_sha256=expected,
                 files=len(manifest['files']), new_npu_tests=0, processes_stopped=0)
    (STAGE / 'snapshot-install-complete-v2.json').write_text(json.dumps(saved, indent=2))
    return saved


def main():
    parser = argparse.ArgumentParser(); parser.add_argument('--node', type=int, choices=(59, 62, 63), required=True)
    parser.add_argument('--pack', action='store_true'); parser.add_argument('--install-sha')
    args = parser.parse_args(); STAGE.mkdir(parents=True, exist_ok=True)
    if args.pack:
        assert args.node == 59 and not args.install_sha
        result = pack()
    else:
        assert args.node in (62, 63) and args.install_sha and len(args.install_sha) == 64
        result = install(args.node, args.install_sha)
    print(json.dumps(result, separators=(',', ':')), flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
