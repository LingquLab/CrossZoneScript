"""从143宿主已安装开发包读取头文件，归档到任务独占目录。"""
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tarfile

directory = Path(DIRECTORY)
directory.mkdir(exist_ok=False)
packages = ['elfutils-devel', 'elfutils-libelf-devel', 'python3-devel']
versions = subprocess.check_output(['rpm', '-q', *packages], timeout=15, text=True).splitlines()
paths = subprocess.check_output(['rpm', '-ql', *packages], timeout=15, text=True).splitlines()
files = []
for name in sorted(set(paths)):
    path = Path(name)
    if not name.startswith('/usr/include/') or not path.is_file():
        continue
    assert str(path.resolve()).startswith('/usr/include/')
    data = path.read_bytes()
    files.append(dict(path=name[1:], size=len(data), sha256=hashlib.sha256(data).hexdigest()))
assert any(item['path'].endswith('/Python.h') for item in files)
assert any(item['path'].endswith('/elfutils/libdwfl.h') for item in files)
archive_path = directory / 'host-development-headers.tar.gz'
with tarfile.open(archive_path, 'w:gz') as archive:
    for row in files:
        data = Path('/' + row['path']).read_bytes()
        assert hashlib.sha256(data).hexdigest() == row['sha256']
        info = tarfile.TarInfo(row['path'])
        info.size, info.mode = len(data), 0o644
        archive.addfile(info, io.BytesIO(data))
    raw = json.dumps(dict(source_host='141.61.94.143', packages=versions, files=files), indent=2).encode()
    info = tarfile.TarInfo('metadata/headers.json')
    info.size, info.mode = len(raw), 0o644
    archive.addfile(info, io.BytesIO(raw))
result = dict(path=str(archive_path), size=archive_path.stat().st_size,
    sha256=hashlib.sha256(archive_path.read_bytes()).hexdigest(), packages=versions, file_count=len(files), npu_tests_run=False)
(directory / 'result.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
print(json.dumps(result))
