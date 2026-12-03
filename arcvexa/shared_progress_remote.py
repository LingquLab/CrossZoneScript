"""只读查看共享环境安装和算子验证进度，不重复安装或启动测试。"""
import datetime
import importlib.metadata
import json
from pathlib import Path
import re
import time


def main():
    root=Path('/home/c00996840/ai/ArcVexa')
    shared=json.loads((root/'.arcvexa/conda.json').read_text())
    prefix=Path(shared['prefix'])
    result=dict(observed_at_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                commit=(root/'REVISION').read_text().strip(),read_only=True)
    wanted={'torch','torch-npu','numpy','pip','cmake','ninja','pybind11','packaging','setuptools','wheel'}
    result['packages']={name:dist.version for dist in importlib.metadata.distributions(
        path=[str(prefix/'lib/python3.12/site-packages')])
        if (name:=(dist.metadata.get('Name') or '')).lower().replace('_','-') in wanted}
    processes=[]
    for path in Path('/proc').iterdir():
        if not path.name.isdigit():
            continue
        try:
            args=path.joinpath('cmdline').read_bytes().decode(errors='replace').split('\0')
            if not any(str(prefix) in arg or arg==str(root/'arcvexa') for arg in args):
                continue
            state=re.search(r'^State:\s+(\S+)',path.joinpath('status').read_text(),re.M).group(1)
            kind='pip_install' if 'pip' in args and 'install' in args else 'operator' if '_operator' in args else 'arcvexa_install' if 'install' in args else 'shared_environment_process'
            processes.append(dict(pid=int(path.name),state=state,kind=kind))
        except (OSError,AttributeError):
            pass
    result['processes']=processes
    reports={}
    for name in ('mc2','tilexr','deepep-lueelu','deepep-ascend'):
        path=root/('run/scripts/green-shared-'+name+'-bootstrap-result.json')
        if path.is_file():
            try:
                saved=json.loads(path.read_text())
                reports[name]={key:saved[key] for key in ('commit','status','installation_passed','api_import_passed',
                               'npu_smoke_passed','failed_stage','error_type','cleanup','devices','post_test_occupancy') if key in saved}
            except json.JSONDecodeError:
                reports[name]=dict(result_being_written=True)
        else:
            reports[name]=dict(result_file_present=False)
    result['backend_reports']=reports
    logs=list((root/'run/scripts').glob('green-shared-mc2-bootstrap_*.log'))
    if logs:
        log=max(logs,key=lambda p:p.stat().st_mtime)
        result['log_age_seconds']=round(time.time()-log.stat().st_mtime)
        lines=log.read_text(errors='replace').splitlines()
        selected=[line for line in lines if re.search(r'^(\+ |Collecting |Downloading |Using cached |Installing collected packages|Successfully installed|ERROR:)|Timeout|timed out',line)]
        result['progress_excerpt']=[re.sub(r'https?://\S+','<download-url>',line)[:350]
                                    for line in selected[-6:] if not re.search(r'password|token|secret|Authorization|PRIVATE KEY',line,re.I)]
        commands=[line for line in lines if line.startswith('+ ')]
        result['last_commands']=[re.sub(r'https?://\S+','<download-url>',line)[:500] for line in commands[-2:]
                                 if not re.search(r'password|secret|Authorization|PRIVATE KEY|token\s*[:=]',line,re.I)]
        result['failure_tail']=[re.sub(r'https?://\S+','<download-url>',line)[:500]
                                for line in [line for line in lines if line.strip()][-8:]
                                if not re.search(r'password|secret|Authorization|PRIVATE KEY|token\s*[:=]',line,re.I)]
    temporary=root/'.arcvexa/tmp/shared-mc2'
    sizes=[]
    for path in temporary.rglob('*'):
        try:
            if path.is_file() and not path.is_symlink():
                stat=path.stat()
                sizes.append((stat.st_size,stat.st_mtime))
        except OSError:
            pass
    sizes.sort(reverse=True)
    result['largest_temporary_downloads']=[dict(bytes=size,age_seconds=round(time.time()-modified)) for size,modified in sizes[:3]]
    print(json.dumps(result))


if __name__=='__main__':
    main()
