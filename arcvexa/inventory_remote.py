"""只读检查绿区构建环境，原始诊断保留在目标服务器。"""
import datetime
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys


def main():
    root = Path('/home/c00996840/ai/ArcVexa')
    assert os.geteuid() == 0
    assert (root/'REVISION').read_text().strip() == '027c481f8ecacb6b19d46491d742033e2583f38f'
    tools = root/'run/scripts/green-inventory-tools'
    tools.mkdir(parents=True, exist_ok=True)
    for name, text in TRANSFERRED_TOOLS.items():
        assert Path(name).name == name
        (tools/name).write_text(text, encoding='utf-8')
    logs = root/'run/scripts'
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    environment = dict(os.environ, GIT_TERMINAL_PROMPT='0', GCM_INTERACTIVE='never')

    def run(label, command, timeout=30, stdin=None):
        try:
            result = subprocess.run(command, input=stdin, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    env=environment, timeout=timeout)
            code, output = result.returncode, result.stdout
        except subprocess.TimeoutExpired as exc:
            code, output = 124, exc.stdout or b''
        except OSError as exc:
            code, output = 127, type(exc).__name__.encode()
        (logs/(label+'_'+stamp+'.log')).write_bytes(output)
        (logs/(label+'_final.log')).write_bytes(output)
        return code, output.decode('utf-8', errors='replace')

    env_code, env_text = run('green-cann-env', ['bash',str(tools/'check_env.sh')], 90)
    npu_code, _ = run('green-npu-info', ['bash',str(tools/'npu_info.sh')], 60)
    listing_code, listing = run('green-npu-list', ['npu-smi','info','-l'], 15)
    tool_versions = {}
    for name in ('git','cmake','ninja','gcc','g++','make'):
        path = shutil.which(name)
        if path:
            code, text = run('green-tool-'+name.replace('+','p'), [path,'--version'], 10)
            tool_versions[name] = dict(path=path,exit_code=code,version=text.splitlines()[0][:160] if text else '')
        else:
            tool_versions[name] = None

    roots = [Path('/usr/local/Ascend/cann'),Path('/usr/local/Ascend/cann/latest'),
             Path('/usr/local/Ascend/ascend-toolkit/latest')]
    roots += list(Path('/usr/local/Ascend').glob('cann-*'))
    roots += [Path(os.environ[key]) for key in ('ASCEND_HOME_PATH','ASCEND_TOOLKIT_HOME') if os.environ.get(key)]
    toolkit_reports = []
    visited = set()
    for candidate in roots:
        if not candidate.is_dir() or candidate.resolve() in visited:
            continue
        visited.add(candidate.resolve())
        code, text = run('green-cann-metadata-'+str(len(visited)), [sys.executable,str(tools/'inspect_cann_state.py'),
                         '--toolkit-root',str(candidate),'--json'], 30)
        if code == 0:
            data = json.loads(text)
            toolkit_reports.append(dict(toolkit=data['toolkit'],driver=data['driver'],soc=data['soc'],
                                        npu_arch=data['npu_arch'],components=data['components']))

    python_candidates = [Path(value) for value in (shutil.which(name) for name in ('python3','python3.11','python3.10','python3.12')) if value]
    for prefix in (root/'.arcvexa/envs',Path('/root/miniconda3/envs'),Path('/home/c00996840/miniconda3/envs')):
        if prefix.is_dir():
            python_candidates += list(prefix.glob('*/bin/python'))[:12]
    python_candidates += [p for p in (Path('/root/miniconda3/bin/python'),Path('/opt/conda/bin/python')) if p.is_file()]
    python_reports = []
    visited = set()
    probe = "import json,sys,importlib.metadata as m; names=['torch','torch-npu','numpy','setuptools','packaging','wheel','pybind11','ninja','cmake']; packages={}; exec(\"for name in names:\\n try: packages[name]=m.version(name)\\n except m.PackageNotFoundError: pass\"); print(json.dumps(dict(python=sys.executable,version=list(sys.version_info[:3]),packages=packages)))"
    for candidate in python_candidates:
        if str(candidate) in visited:
            continue
        visited.add(str(candidate))
        code, text = run('green-python-'+str(len(visited)), [str(candidate),'-c',probe], 20)
        if code == 0:
            python_reports.append(json.loads(text))

    inventory = {'version':1,'defaults':{'devices':list(range(8)),'probe_timeout_seconds':15},
                 'environments':[{'name':'green-local','ssh':'local'}]}
    inventory_path = logs/'green-env-list.json'
    inventory_path.write_text(json.dumps(inventory), encoding='utf-8')
    occupancy_code, occupancy_text = run('green-npu-occupancy',[sys.executable,str(tools/'check_npu_status.py'),str(inventory_path)], 45)
    try:
        occupancy = json.loads(occupancy_text)
        device_states = [{key:item[key] for key in ('id','state')} for item in occupancy['environments'][0]['devices']]
    except (ValueError,KeyError,IndexError,TypeError):
        device_states = []

    sources = []
    for name in ('tilexr','deepep-lueelu','deepep-ascend','ops-transformer'):
        for location in (root/'.arcvexa/sources'/name,Path('/home/c00996840/ai')/name,
                         Path('/home/c00996840/ai')/{'tilexr':'TileXR','deepep-ascend':'DeepEP-Ascend','deepep-lueelu':'deepep','ops-transformer':'ops-transformer'}[name]):
            if not location.is_dir():
                continue
            item = dict(backend=name,path=str(location),git_metadata=(location/'.git').exists())
            if item['git_metadata']:
                code, text = run('green-source-'+name,['git','-C',str(location),'rev-parse','HEAD'])
                item['commit'] = text.strip() if code == 0 and re.fullmatch('[0-9a-f]{40}',text.strip()) else None
            sources.append(item)
    git_access = {}
    for name,remote in [('tilexr','https://github.com/LingquLab/TileXR.git'),
                        ('deepep-lueelu','https://github.com/lueelu/deepep.git'),
                        ('deepep-ascend','https://github.com/deepseek-ai/DeepEP-Ascend.git')]:
        code, text = run('green-git-access-'+name,['git','ls-remote','--exit-code',remote,'refs/heads/main'],40)
        match = re.search(r'^([0-9a-f]{40})\s',text,re.M)
        git_access[name] = dict(exit_code=code,commit=match[1] if match and code == 0 else None,
                               authentication_error=any(value in text.lower() for value in ('authentication failed','could not read username','terminal prompts disabled','repository not found')))
    free = shutil.disk_usage(root).free
    result = dict(probes_completed=True,architecture=platform.machine(),python=sys.version.split()[0],
                  os=platform.freedesktop_os_release() if hasattr(platform,'freedesktop_os_release') else {},
                  cpu_count=os.cpu_count(),disk_free_bytes=free,cann_env_exit_code=env_code,npu_info_exit_code=npu_code,
                  npu_listing_exit_code=listing_code,npu_listing=listing[:3000],
                  cann_warning_count=env_text.count('[warn]'),cann_error_count=env_text.count('[error]'),
                  toolkits=toolkit_reports,tools=tool_versions,pythons=python_reports,
                  occupancy_exit_code=occupancy_code,devices=device_states,existing_sources=sources,git_access=git_access,
                  detailed_logs=str(logs))
    (logs/'green-backend-inventory.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
