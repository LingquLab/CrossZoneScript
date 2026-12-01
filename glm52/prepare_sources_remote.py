# Copyright (c) 2026 TileXR Project.
# Prepare immutable public source files independently of the active framework installer.
import hashlib
import json
from pathlib import Path, PurePosixPath
import tarfile
import zipfile

ROOT = Path('/home/ma-user/work/GLM')
REV = 'ced6857afa0ea7b2e3f0846a62e1394e90f15607'
ARCHIVE_SHA = '5309f930285a26629e3e49a8d022f81c0f99b2490e24fa86dddbd2cd4986dfee'
archive = ROOT / ('sources/vllm-' + REV + '.tar.gz')
wheel = ROOT / 'packages/vllm_ascend-0.30.0-cp311-cp311-manylinux_2_34_aarch64.whl'
assert hashlib.sha256(archive.read_bytes()).hexdigest() == ARCHIVE_SHA
assert hashlib.sha256(wheel.read_bytes()).hexdigest() == 'ce7dc778fe84687eeb0886362cf26427e6e935b6501677d88caee750e63c2cd6'
target = ROOT / ('sources/vllm-' + REV)
receipt = ROOT / '.deployment-f0e03742/source-preparation-1.json'
assert not receipt.exists() and not target.exists(), 'inspect earlier source preparation first'
partial = target.with_name(target.name + '.extract-f0e03742.partial')
assert not partial.exists(), 'inspect incomplete extraction first'
report = {'kernel_launch_requested': False, 'status': 'FAIL', 'source_commit': REV, 'source_archive_sha256': ARCHIVE_SHA, 'source_path': str(target), 'extracted_files': 0, 'skipped_nonruntime_links': 0}
try:
    with tarfile.open(archive, 'r:gz') as source:
        members = source.getmembers()
        assert len(members) < 30000 and sum(m.size for m in members) < 1073741824
        for member in members:
            path = PurePosixPath(member.name)
            assert not path.is_absolute() and '..' not in path.parts and path.parts[0] == 'vllm-' + REV
            if member.issym() or member.islnk():
                assert path.parts[1:3] == ('.claude', 'skills'), 'unexpected source symlink'
            else:
                assert member.isfile() or member.isdir(), 'unexpected archive member'
        partial.mkdir()
        for member in members:
            path = PurePosixPath(member.name)
            if member.issym() or member.islnk():
                report['skipped_nonruntime_links'] += 1
                continue
            destination = partial.joinpath(*path.parts[1:])
            if member.isdir():
                destination.mkdir(parents=True, exist_ok=True)
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                with source.extractfile(member) as incoming, destination.open('xb') as outgoing:
                    while True:
                        block = incoming.read(1048576)
                        if not block:
                            break
                        outgoing.write(block)
                destination.chmod(member.mode & 0o777)
                report['extracted_files'] += 1
    partial.rename(target)
    requirements = (target / 'requirements/common.txt').read_text()
    report['source_fastapi_requirement'] = next(line.split('#')[0].strip() for line in requirements.splitlines() if line.startswith('fastapi'))
    with zipfile.ZipFile(wheel) as package:
        metadata = package.read(next(name for name in package.namelist() if name.endswith('.dist-info/METADATA'))).decode()
        report['plugin_fastapi_requirement'] = next(line for line in metadata.splitlines() if line.startswith('Requires-Dist: fastapi'))
        report['plugin_device_type_A5'] = "__device_type__ = 'A5'" in package.read('vllm_ascend/_build_info.py').decode()
    report['runtime_paths'] = {path: Path(path).exists() for path in ['/usr/local/Ascend/nnal', '/usr/local/Ascend/nnal/atb/latest', '/usr/local/Ascend/atb/latest', '/usr/local/Ascend/cann-9.2.2/nnal', '/usr/local/Ascend/driver/lib64/driver/libascend_hal.so']}
    report['status'] = 'SOURCE_PREPARED_DEPENDENCY_CONFLICT_IDENTIFIED'
except Exception as error:
    report['error_class'] = type(error).__name__
receipt.write_text(json.dumps(report))
print(json.dumps(report))
raise SystemExit(0 if report['status'] == 'SOURCE_PREPARED_DEPENDENCY_CONFLICT_IDENTIFIED' else 1)
