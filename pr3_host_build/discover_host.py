"""限定路径寻找可复用宿主虚拟环境、SDK来源及RPM依赖，不进入容器。"""
import hashlib
import json
from pathlib import Path
import re
import subprocess

root = Path('/home/c00996840/ai/DeepGEMM-Ascend')
logs = root / 'deployments' / ('pr3-host-discover-' + RUN_ID)
logs.mkdir(exist_ok=False)
report = dict(host=HOST, execution_context='host', npu_tests_run=False, container_commands_run=False,
              log_dir=str(logs), environments=[], sdk_candidates=[])
try:
    patterns = [('/root/miniconda3/envs', '*/bin/python'), ('/root/anaconda3/envs', '*/bin/python'),
                ('/opt', '*/bin/python'), ('/opt', '*/venv/bin/python'),
                ('/home/c00996840/ai', '*/.venv/bin/python'), ('/home/c00996840/ai', '*/venv/bin/python'),
                ('/usr/local', 'python*/bin/python3')]
    candidates = set()
    for base, pattern in patterns:
        for path in Path(base).glob(pattern):
            if path.is_file():
                candidates.add(str(path))
    assert len(candidates) <= 24, 'too_many_host_python_candidates'
    probe = '''import importlib.metadata as m,json,platform,sys
out={'python':sys.executable,'prefix':sys.prefix,'version':platform.python_version(),'packages':{}}
for name in ('torch','torch-npu','tilelang','pybind11','ninja','numpy','wheel'):
 try:
  d=m.distribution(name);out['packages'][name]={'version':d.version,'location':str(d.locate_file(''))}
 except m.PackageNotFoundError:out['packages'][name]=None
print(json.dumps(out))
'''
    for index, python in enumerate(sorted(candidates)):
        p = subprocess.run([python, '-B', '-c', probe], capture_output=True, timeout=8)
        (logs / ('environment-' + str(index) + '.log')).write_bytes(p.stdout + p.stderr)
        row = dict(requested_python=python, exit_code=p.returncode)
        if p.returncode == 0:
            row.update(json.loads(p.stdout))
        report['environments'].append(row)
    base = Path('/opt/tilexr-comm-nightly-86d5')
    if base.is_dir():
        for path in [base, base / 'source', base / 'src', base / 'TileXR']:
            if not path.is_dir():
                continue
            row = dict(path=str(path), git=(path / '.git').exists())
            if row['git']:
                p = subprocess.run(['git', '-C', str(path), 'rev-parse', 'HEAD'], capture_output=True, timeout=8)
                row['head'] = p.stdout.decode().strip() if p.returncode == 0 else None
            provenance = []
            for name in ('REVISION', 'version.json', 'manifest.json', 'provenance.json', 'build-info.json'):
                file = path / name
                if not file.is_file() or file.stat().st_size > 128 * 1024:
                    continue
                raw = file.read_text(errors='replace')
                # 只输出固定长度SHA，不输出原始配置/来源URL或其他内容。
                shas = sorted(set(re.findall(r'(?<![0-9a-f])[0-9a-f]{40}(?![0-9a-f])', raw)))[:8]
                provenance.append(dict(path=str(file), sha_candidates=shas))
            row['provenance_files'] = provenance
            row['library_files'] = []
            for directory in (path / 'lib', path / 'lib64', path / 'install/lib', path / 'install/lib64'):
                for library in directory.glob('libtile*comm*.so*'):
                    if library.is_file() and len(row['library_files']) < 8:
                        row['library_files'].append(dict(path=str(library), realpath=str(library.resolve()), size=library.stat().st_size))
            report['sdk_candidates'].append(row)
    for label, argv in [('rpm', ['rpm', '-q', 'elfutils-devel', 'elfutils-libelf-devel', 'python3-devel']),
                        ('elfutils-owner', ['rpm', '-qf', '/usr/include/elfutils/libdwfl.h']),
                        ('runtime-libraries', ['ldconfig', '-p'])]:
        p = subprocess.run(argv, capture_output=True, timeout=15)
        (logs / (label + '.log')).write_bytes(p.stdout + p.stderr)
        lines = p.stdout.decode(errors='replace').splitlines()
        if label == 'runtime-libraries':
            lines = [line.strip() for line in lines if any(name in line for name in ('libdw.so', 'libelf.so'))]
        report[label] = dict(exit_code=p.returncode, lines=lines[:8])
    report['status'] = 'passed'
except Exception as exc:
    report.update(status='failed', error_type=type(exc).__name__,
                  reason=str(exc) if isinstance(exc, AssertionError) else 'inspect_task_local_logs')
(logs / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
print(json.dumps(report))
raise SystemExit(0 if report['status'] == 'passed' else 1)
