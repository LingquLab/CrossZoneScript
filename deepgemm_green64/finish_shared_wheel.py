"""从既有CANN环境及SDK安装目录续建，产物均写入当前任务的共享work。"""
import fcntl
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import zipfile

work = Path('/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/work')
source = work / 'DeepGEMM-Ascend'
sdk = work / 'TileXR/install/lib64/libtile-comm.so'
python = work / 'venv/bin/python3'
logs = work / 'logs'
candidate = '2ff3f36a450a721cce0439cbf674c31a67ec8a6d'
sdk_revision = '365cb557d05ffa9d94e5d04b41596d08a3df0385'


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def run(args, label, cwd, timeout):
    path = logs / (label + '.log')
    with path.open('wb') as log:
        proc = subprocess.run(args, cwd=cwd, stdout=log, stderr=subprocess.STDOUT,
                              stdin=subprocess.DEVNULL, timeout=timeout)
    if proc.returncode:
        first = []
        for line in path.read_text(errors='replace').splitlines():
            if re.search(r':\d+.*?error:|fatal error:|undefined reference|cannot find -l|'
                         r'^\s*[\w.]+(?:Error|Exception):|No such file|Permission denied|'
                         r'No space left|Killed signal|not a supported wheel', line, re.I):
                first.append(line.strip()[:600])
            if len(first) == 4:
                break
        raise RuntimeError(f'{label} rc={proc.returncode} log={path} ' + ' | '.join(first))
    return path


def git(path, *args):
    return subprocess.check_output(['git', '-C', path, *args], text=True, timeout=30).strip()


def main():
    assert sys.prefix == str(work/'venv')
    assert git(source, 'rev-parse', 'HEAD') == candidate
    assert git(work/'TileXR/source', 'rev-parse', 'HEAD') == sdk_revision
    assert digest(sdk) == '7b00ff01f464d7eb3844e6f1ef14eb36aa3e7dc0da819bd303b838ce1f22c259'
    patches = git(source, 'diff', 'HEAD', '--name-only').splitlines()
    assert sorted(patches) == ['csrc/apis/aclnn.hpp', 'deep_gemm/__init__.py'], patches
    assert os.environ['ASCEND_HOME_PATH'].rstrip('/') == '/usr/local/Ascend/cann-9.2.1'
    archive_paths = []
    for name, sha in PACKAGES.items():
        artifact = work/'incoming'/name
        assert digest(artifact) == sha, name
        archive_paths.append(str(artifact))
    pip = [str(python), '-m', 'pip', '--disable-pip-version-check']
    run(pip + ['install', '--no-index', '--no-deps', *archive_paths], 'parser-install-06', work, 180)
    versions = {p: importlib.metadata.version(p) for p in ('tree-sitter', 'tree-sitter-cpp')}
    assert versions == {'tree-sitter': '0.27.0', 'tree-sitter-cpp': '0.23.4'}, versions
    with tempfile.TemporaryDirectory(dir=work/'wheels', prefix='.build-') as tmp:
        # 安装目录和构建设置沿用第5轮，只在wheel构建子进程关闭Torch后端自动加载。
        run(['env','TORCH_DEVICE_BACKEND_AUTOLOAD=0',*pip,'wheel','--no-index',
             '--no-build-isolation','--no-deps','.', '-w',tmp], 'deepgemm-wheel-06', source, 2400)
        wheel, = Path(tmp).glob('deep_gemm-*.whl')
        with zipfile.ZipFile(wheel) as archive:
            assert archive.testzip() is None
            stub = archive.getinfo('deep_gemm/_C.pyi')
            assert stub.file_size > 0
            extension, = (name for name in archive.namelist() if name.startswith('deep_gemm/_C.') and name.endswith('.so'))
            with archive.open(extension) as binary:
                elf = binary.read(20)
            assert elf[:6] == b'\x7fELF\x02\x01' and int.from_bytes(elf[16:18], 'little') == 3
            assert int.from_bytes(elf[18:20], 'little') == 183, 'expected AArch64 extension'
        final_wheel = work/'wheels'/wheel.name
        wheel.replace(final_wheel)
    result = dict(candidate=candidate,sdk_commit=sdk_revision,source=str(source),sdk_source=str(work/'TileXR/source'),
                  sdk_install=str(work/'TileXR/install'),python=str(python),runtime_env=str(work/'runtime.env.sh'),
                  selected_toolkit=os.environ['ASCEND_HOME_PATH'],wheel=str(final_wheel),
                  wheel_sha256=digest(final_wheel),sdk_library=str(sdk),sdk_library_sha256=digest(sdk),
                  parser_versions=versions,compatibility_patches=patches,
                  extension=extension,elf_machine='AArch64',stub_bytes=stub.file_size,
                  wheel_log=str(logs/'deepgemm-wheel-06.log'),npu_workloads_started=False)
    dst = work/'wheel-build-result.json'
    pending = dst.with_suffix('.tmp')
    pending.write_text(json.dumps(result,indent=2)+'\n')
    pending.replace(dst)
    print(json.dumps(result))


with (work/'prepare-build.lock').open('a+') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    main()
