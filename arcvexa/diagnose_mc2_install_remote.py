"""只读检查本轮安装的进程、包状态和下载进度，不重试安装。"""
import importlib.metadata
import json
from pathlib import Path
import re
import time


def main():
    root = Path('/home/c00996840/ai/ArcVexa')
    runtime = root / '.arcvexa'
    result = dict(inspection_complete=True, installation_repeated=False, npu_workload_started_by_inspection=False,
                  commit=(root / 'REVISION').read_text().strip())
    assert result['commit'] == 'fb81ed926c929cc4ab269bee4c4e3692adc800fc'
    processes = []
    for path in Path('/proc').iterdir():
        if not path.name.isdigit():
            continue
        try:
            args = path.joinpath('cmdline').read_bytes().decode(errors='replace').split('\0')
            if not any(str(runtime) in arg or arg == str(root / 'arcvexa') for arg in args):
                continue
            status = path.joinpath('status').read_text()
            parent = re.search(r'^PPid:\s+(\d+)', status, re.M)
            state = re.search(r'^State:\s+(\S+)', status, re.M)
            label = 'pip_install' if 'pip' in args and 'install' in args else 'arcvexa_install' if 'install' in args else 'project_process'
            processes.append(dict(pid=int(path.name), parent_pid=int(parent.group(1)), state=state.group(1), kind=label))
        except (OSError, ValueError, AttributeError):
            continue
    result['project_processes'] = processes
    environments = {}
    for name in ('common', 'mc2'):
        env = runtime / 'envs' / name
        library = env / 'lib/python3.11/site-packages'
        wanted = {'pip', 'torch', 'torch-npu', 'numpy', 'filelock', 'ninja', 'sympy', 'fsspec', 'networkx', 'jinja2'}
        packages = {d.metadata['Name']: d.version for d in importlib.metadata.distributions(path=[str(library)])
                    if d.metadata['Name'].lower().replace('_', '-') in wanted}
        environments[name] = dict(python_exists=(env / 'bin/python').is_file(), packages=packages)
    result['environments'] = environments
    downloads = {}
    for name in ('cache/pip', 'tmp/mc2-bootstrap'):
        folder = runtime / name
        files = list(folder.rglob('*')) if folder.is_dir() else []
        sizes = []
        for path in files:
            if path.is_file() and not path.is_symlink():
                stat = path.stat()
                sizes.append((stat.st_size, stat.st_mtime, path.suffix))
        sizes.sort(reverse=True)
        downloads[name] = dict(file_count=len(sizes), bytes=sum(v[0] for v in sizes),
                               largest_files=[dict(bytes=size, age_seconds=round(time.time()-modified), suffix=suffix)
                                              for size, modified, suffix in sizes[:5]])
    result['downloads'] = downloads
    log = max((root / 'run/scripts').glob('green-mc2-bootstrap_*.log'), key=lambda p: p.stat().st_mtime)
    result['latest_log_age_seconds'] = round(time.time() - log.stat().st_mtime)
    lines = log.read_text(errors='replace').splitlines() if log.is_file() else []
    selected = [line for line in lines if re.search(r'^(\+ |Collecting |Downloading |Using cached |Installing collected packages|Successfully installed|ERROR:)|Timeout|timed out|[0-9]+\.[0-9]+/[0-9]+\.[0-9]+ [kMG]B', line)]
    excerpt = []
    for line in selected[-8:]:
        line = re.sub(r'https?://\S+', '<download-url>', line)
        if re.search(r'password|token|secret|Authorization|PRIVATE KEY', line, re.I):
            continue
        excerpt.append(line[:400])
    result['install_progress_excerpt'] = excerpt
    print(json.dumps(result))


if __name__ == '__main__':
    main()
