import json
import os
from pathlib import Path
import shutil
import subprocess


BASE = Path('D:/7_server_check/crose-zone/pr5-7c66414-ep32-bs512-e192-948612e9')
WORK = BASE.parent / 'pr43-44dfea9-64p-bs256-e384-948612e9'
ROOT = '/tmp/codex-pr5-ep32-948612e9'
TASK = ROOT + '/pr43-44dfea9-64p-bs256-e384'
CONTAINER = 'deepep_test_zzy'
COMMIT = '44dfea92e124bcd95e069de3ae3a17e378abcf15'
HOSTS = ['141.61.94.139', '141.61.94.143', '141.61.94.151',
         '141.61.94.99', '141.61.94.111', '141.61.94.103', '141.61.94.107', '141.61.94.147']


def programs():
    candidate = Path(os.environ.get('WINDIR', 'C:/Windows')) / 'System32/OpenSSH/ssh.exe'
    ssh = str(candidate) if candidate.is_file() else shutil.which('ssh')
    scp = str(Path(ssh).with_name('scp.exe')) if Path(ssh).suffix.lower() == '.exe' else shutil.which('scp')
    return ssh, scp


def command(argv, timeout=120, **kwargs):
    result = subprocess.run(argv, capture_output=True, timeout=timeout, **kwargs)
    if result.returncode:
        error = result.stderr
        if isinstance(error, bytes):
            error = error.decode(errors='replace')
        raise RuntimeError(f'{Path(str(argv[0])).name} exit {result.returncode}: {error[-900:]}')
    return result.stdout


def ssh_args(host):
    return [programs()[0], '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
            '-o', 'StrictHostKeyChecking=accept-new', 'root@' + host]


def rpc(host, source, timeout=60):
    compile(source, 'remote_host', 'exec')
    return json.loads(command(ssh_args(host) + ['python3 -'], timeout, input=source, text=True))


def inside(host, source, timeout=60, shell=False):
    compile(source, 'remote_container', 'exec')
    target = ['docker', 'exec', '-i', CONTAINER]
    target += (['bash', '-c', '. /usr/local/Ascend/cann/set_env.sh >/dev/null 2>&1 && exec python3 -']
               if shell else ['python3', '-'])
    wrapper = ('import subprocess,sys\n'
               f'p=subprocess.run({target!r}, input={source!r}, text=True, capture_output=True, timeout={timeout})\n'
               'sys.stdout.write(p.stdout)\nsys.stderr.write(p.stderr)\nsys.exit(p.returncode)\n')
    return rpc(host, wrapper, timeout + 20)


def copy(source, target):
    command([programs()[1], '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8',
             '-o', 'StrictHostKeyChecking=accept-new', str(source), str(target)])


def stage_files(host, files):
    staging = '/tmp/codex-pr43-inputs'
    rpc(host, f'import pathlib,json\npathlib.Path({staging!r}).mkdir(exist_ok=True)\nprint(json.dumps({{"pass":True}}))\n')
    for source, target in files:
        temporary = staging + '/' + Path(source).name
        copy(source, 'root@' + host + ':' + temporary)
        commands = [['docker', 'exec', CONTAINER, 'mkdir', '-p', str(Path(target).parent).replace('\\', '/')],
                    ['docker', 'cp', temporary, CONTAINER + ':' + target]]
        rpc(host, 'import subprocess,json\n'
            f'for argv in {commands!r}:\n'
            ' p=subprocess.run(argv,capture_output=True,text=True,timeout=45)\n'
            ' assert p.returncode==0,p.stderr[-700:]\n'
            'print(json.dumps({"pass":True}))\n', 110)
