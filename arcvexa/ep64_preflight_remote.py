"""只读核实 EP64 节点环境；不导入 Torch、不启动容器或设备任务。"""
import concurrent.futures
import json
import os
from pathlib import Path
import platform
import shutil
import socket
import subprocess
import sys


def capture(argv, timeout=20, data=None):
    try:
        p = subprocess.run(argv, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
        return p.returncode, p.stdout.decode('utf-8', 'replace')
    except subprocess.TimeoutExpired:
        return -1, ''
    except OSError:
        return -2, ''


def main():
    assert os.geteuid() == 0
    root = Path('/home/c00996840/ai/ArcVexa')
    inventory = dict(version=1, defaults=dict(devices=list(range(8)), probe_timeout_seconds=12),
                     environments=[dict(name='ep64-local', ssh='local')])
    code, text = capture([sys.executable, '-B', '-c', STATUS_SOURCE, '-'], timeout=60,
                         data=json.dumps(inventory).encode())
    occupancy = json.loads(text) if text else {}
    devices = [dict(id=d['id'], state=d['state']) for e in occupancy.get('environments', [])
               for d in e.get('devices', [])]
    npu = shutil.which('npu-smi')
    npu_code, npu_info = capture([npu, 'info']) if npu else (-2, '')
    prefixes = [Path('/root/miniconda3'), Path('/root/miniforge3'), Path('/root/anaconda3'),
                Path('/opt/conda'), Path('/home/c00996840/miniconda3'), root/'.arcvexa/conda']
    pythons = [Path(sys.executable)]
    for prefix in prefixes:
        pythons += [prefix/'bin/python', prefix/'envs/arc-vexa/bin/python']
    package_probe = '''import importlib.metadata as m,importlib.util as u,json,sys
result={'python':sys.executable,'version':sys.version.split()[0],'modules':{}}
for name in ('torch','torch_npu','deep_ep','deep_jit','numpy'):
    spec=u.find_spec(name)
    result['modules'][name]=None if spec is None else spec.origin
result['distributions']={}
for name in ('torch','torch-npu','deep-ep','numpy'):
    try: result['distributions'][name]=m.version(name)
    except m.PackageNotFoundError: pass
print(json.dumps(result))
'''
    environments = []
    seen = set()
    for python in pythons:
        if not python.is_file() or str(python) in seen:
            continue
        seen.add(str(python))
        rc, payload = capture([str(python), '-B', '-c', package_probe], timeout=25)
        environments.append(json.loads(payload) if rc == 0 else dict(python=str(python), probe_exit_code=rc))
    toolkit_paths = [Path('/usr/local/Ascend/ascend-toolkit/latest'), Path('/usr/local/Ascend/cann/latest')]
    toolkit_paths += sorted(Path('/usr/local/Ascend').glob('cann-*'))
    toolkits = []
    for path in toolkit_paths:
        if not path.is_dir():
            continue
        info = []
        for metadata in (path/'version.cfg', path/'version.info', path/'aarch64-linux/ascend_toolkit_install.info'):
            if metadata.is_file():
                info.extend(line[:180] for line in metadata.read_text(errors='replace').splitlines()
                            if line.lower().startswith(('version=', 'version:', 'version =')))
        toolkits.append(dict(path=str(path), realpath=str(path.resolve()), version_claims=info[:8]))
    def reach(host):
        try:
            with socket.create_connection((host, 22), timeout=3):
                return dict(host=host, tcp22=True)
        except OSError:
            return dict(host=host, tcp22=False)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        peers = list(pool.map(reach, HOSTS))
    result = dict(inspection_complete=True, read_only=True, architecture=platform.machine(),
                  kernel=platform.release(), deployment_exists=root.is_dir(), toolkits=toolkits,
                  python_environments=environments, occupancy_exit_code=code, devices=devices,
                  safe_to_use=code == 0 and occupancy.get('safe_to_use') is True and len(devices) == 8,
                  npu_info_exit_code=npu_code, npu_info=npu_info[:5000], peer_tcp22=peers,
                  tools={name: shutil.which(name) for name in ('cmake','gcc','g++','ninja','docker')},
                  communication_nodes={name: sorted(p.name for p in Path('/dev', name).iterdir())
                                       if Path('/dev', name).is_dir() else []
                                       for name in ('infiniband','uburma')}, npu_tests_run=False)
    print(json.dumps(result))


if __name__ == '__main__':
    main()
