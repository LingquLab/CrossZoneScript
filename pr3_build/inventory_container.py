"""容器内纯静态依赖清单；不导入torch/torch_npu或候选包、不查询设备。"""
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys


def version(argv):
    try:
        result = subprocess.run(argv, capture_output=True, timeout=8)
        text = (result.stdout + result.stderr).decode('utf-8', errors='replace').splitlines()
        return dict(exit_code=result.returncode, first_line=text[0][:180] if text else '')
    except Exception as exc:
        return dict(error_type=type(exc).__name__)


packages = {}
for name in ('torch', 'torch-npu', 'tilelang', 'tilelang-ascend', 'pybind11', 'setuptools', 'wheel',
             'ninja', 'numpy', 'tree-sitter', 'tree-sitter-cpp', 'tilexr'):
    try:
        distribution = importlib.metadata.distribution(name)
        packages[name] = dict(version=distribution.version, location=str(distribution.locate_file('')))
    except importlib.metadata.PackageNotFoundError:
        packages[name] = None

toolkits = []
roots = {Path(p) for p in (os.getenv('ASCEND_HOME_PATH'), os.getenv('ASCEND_TOOLKIT_HOME'),
         '/usr/local/Ascend/cann-9.3.0', '/usr/local/Ascend/ascend-toolkit/latest', '/usr/local/Ascend/latest') if p}
for root in sorted(roots):
    if root.is_dir():
        compiler = root / 'tools/hcc/bin' / (platform.machine() + '-target-linux-gnu-g++')
        toolkits.append(dict(root=str(root), realpath=str(root.resolve()),
            set_env=(root / 'set_env.sh').is_file(), acl_header=(root / 'include/acl/acl.h').is_file(),
            hccl_header=(root / 'include/hccl/hccl.h').is_file(),
            host_compiler=str(compiler) if compiler.is_file() else None,
            libraries={name: (root / 'lib64' / ('lib' + name + '.so')).exists()
                       for name in ('ascendcl', 'hccl', 'hccl_fwk', 'hcomm', 'opapi')}))

sources = []
for parent in map(Path, ('/home/c00996840/ai', '/root', '/workspace', '/opt')):
    if not parent.is_dir():
        continue
    for path in parent.iterdir():
        if not any(name in path.name.lower() for name in ('deepgemm', 'tilexr')):
            continue
        if len(sources) >= 24:
            break
        row = dict(path=str(path), git=(path / '.git').exists())
        if row['git']:
            p = subprocess.run(['git', '-C', str(path), 'rev-parse', 'HEAD'], capture_output=True, timeout=8)
            row['head'] = p.stdout.decode().strip() if p.returncode == 0 else None
        sources.append(row)

result = dict(python=sys.executable, python_version=platform.python_version(), architecture=platform.machine(),
    prefix=sys.prefix, packages=packages, toolkits=toolkits, sources=sources,
    tools={name: shutil.which(name) for name in ('git', 'c++', 'g++', 'gcc', 'cmake', 'ninja', 'readelf', 'ldd', 'pip')},
    compiler_version=version(['c++', '--version']),
    elfutils_headers={path: Path(path).is_file() for path in ('/usr/include/elfutils/libdwfl.h', '/usr/include/libelf.h')},
    worker_env_exists=Path('/opt/deepgemm-ep64/etc/worker-env.sh').is_file(),
    disk_free_bytes=shutil.disk_usage('/home' if Path('/home').is_dir() else '/').free,
    npu_tests_run=False, device_queries_run=False)
print('PR3_BUILD_JSON=' + json.dumps(result), flush=True)
