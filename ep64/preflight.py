import concurrent.futures
import datetime
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

HOSTS = ['7.248.102.' + str(i) for i in range(57, 65)]


class Gateway:
    def __enter__(self):
        self.temporary = tempfile.TemporaryDirectory(prefix='ep64-t4-')
        root = Path(self.temporary.name)
        guide = Path(r'D:\project\moegaMoePod\环境信息\EP64-机器登录说明.md').read_text(encoding='utf-8-sig')
        rows = [line for line in guide.splitlines() if line.startswith('| 跳板机 |')]
        assert len(rows) == 1, 'LOGIN_FIELD_AMBIGUOUS'
        match = re.search(r'密码\s*[:：]?\s*[\x60]([^\x60\r\n]+)[\x60]', rows[0])
        assert match, 'LOGIN_FIELD_MISSING'
        windows = Path(os.environ.get('SystemRoot', r'C:\Windows'))
        compilers = [windows / 'Microsoft.NET' / arch / 'v4.0.30319' / 'csc.exe' for arch in ('Framework64', 'Framework')]
        compiler = next((p for p in compilers if p.is_file()), None)
        assert compiler, 'HELPER_COMPILER_MISSING'
        source = root / 'AskPass.cs'
        helper = root / 'AskPass.exe'
        source.write_text('''using System;
public class AskPass {
  public static int Main(string[] args) {
    string prompt = string.Join(" ", args);
    if (!prompt.Contains("7.221.134.132") || !prompt.ToLowerInvariant().Contains("password")) return 1;
    string value = Environment.GetEnvironmentVariable("EP64_JUMP_SECRET");
    if (string.IsNullOrEmpty(value)) return 1;
    Console.WriteLine(value);
    return 0;
  }
}
''', encoding='utf-8')
        result = subprocess.run([str(compiler), '/nologo', '/target:exe', '/out:' + str(helper), str(source)], capture_output=True, timeout=25)
        assert result.returncode == 0 and helper.is_file(), 'HELPER_BUILD_FAILED'
        self.ssh = shutil.which('ssh')
        assert self.ssh, 'SSH_UNAVAILABLE'
        self.environment = os.environ.copy()
        self.environment.update(SSH_ASKPASS=str(helper), SSH_ASKPASS_REQUIRE='force', DISPLAY='ep64:0', EP64_JUMP_SECRET=match[1])
        return self

    def __exit__(self, *args):
        self.environment.pop('EP64_JUMP_SECRET', None)
        self.temporary.cleanup()

    def run(self, host, command, timeout=50):
        assert host in HOSTS, 'UNEXPECTED_TARGET'
        inner = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=8', '-o', 'ConnectionAttempts=1',
                 '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=2',
                 'root@' + host, command]
        outer = [self.ssh, '-T', '-p', '8120', '-o', 'PreferredAuthentications=password', '-o', 'PubkeyAuthentication=no',
                 '-o', 'NumberOfPasswordPrompts=1', '-o', 'ConnectTimeout=8', '-o', 'ConnectionAttempts=1',
                 '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=2',
                 'root@7.221.134.132', shlex.join(inner)]
        return subprocess.run(outer, env=self.environment, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout)


REMOTE = r'''
import concurrent.futures
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

def check(device):
    smi = shutil.which('npu-smi') or '/usr/local/sbin/npu-smi'
    try:
        result = subprocess.run([smi, 'info', '-t', 'proc-mem', '-i', str(device)], capture_output=True, text=True, timeout=7)
    except (OSError, subprocess.TimeoutExpired):
        return 'unknown'
    if result.returncode or result.stderr:
        return 'unknown'
    identified = re.search(r'NPU ID\s*:\s*' + str(device) + r'(?:\s|$)', result.stdout)
    if not identified:
        return 'unknown'
    if re.search(r'Process id\s*:', result.stdout, re.I):
        return 'busy'
    return 'idle'

with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    devices = list(pool.map(check, range(8)))
repos = []
binaries = []
deadline = time.monotonic() + 6
queue = [(Path(p), 0) for p in ('/root', '/data', '/home', '/workspace', '/opt')]
seen = 0
while queue and time.monotonic() < deadline and seen < 1600:
    current, depth = queue.pop(0)
    seen += 1
    try:
        if (current / 'tests/moonep_combine_ht/perf_suite/T4_inter_core_scale/run.py').is_file():
            def git(*args):
                result = subprocess.run(['git', '-C', str(current), *args], capture_output=True, text=True, timeout=3)
                return result.stdout.strip() if result.returncode == 0 else None
            repos.append({'path':str(current), 'head':git('rev-parse', 'HEAD'), 'branch':git('branch', '--show-current')})
            for sub in ('build', 'build_ep', 'build_combine_ht', 'install', 'tests/moonep_combine_ht'):
                base = current / sub
                if base.is_dir():
                    for directory, dirs, files in os.walk(base):
                        relative = Path(directory).relative_to(base)
                        if len(relative.parts) >= 4:
                            dirs.clear()
                        dirs[:] = [d for d in dirs if d not in ('CMakeFiles', '.git')]
                        if 'tilexr_combine_ht_test' in files:
                            binaries.append(str(Path(directory) / 'tilexr_combine_ht_test'))
                        if time.monotonic() >= deadline:
                            break
            continue
        if depth < 3:
            children = list(current.iterdir())
            queue.extend((child, depth + 1) for child in children[:150] if child.is_dir() and not child.is_symlink() and child.name not in ('.git', '.cache', 'proc', 'sys', 'venv', 'node_modules', 'site-packages', 'anaconda3', 'miniconda3'))
    except (OSError, subprocess.SubprocessError):
        continue
containers = []
if shutil.which('docker'):
    try:
        result = subprocess.run(['docker', 'ps', '--format', '{{.Names}}'], capture_output=True, text=True, timeout=4)
        if result.returncode == 0:
            containers = result.stdout.splitlines()[:12]
    except (OSError, subprocess.SubprocessError):
        pass
print(json.dumps({'devices':devices, 'repos':repos[:8], 'binaries':binaries[:12], 'tools':{name:bool(shutil.which(name)) for name in ('mpirun', 'cmake', 'npu-smi', 'msprof')}, 'cann': [str(p) for p in Path('/usr/local/Ascend').glob('*/set_env.sh')][:8], 'containers':containers}))
'''


def main():
    inventory = {'version':1, 'defaults':{'user':'root', 'port':22, 'devices':list(range(8))},
                 'environments':[{'name':'ep64-' + str(i), 'host':host} for i, host in enumerate(HOSTS)]}
    state = Path.cwd() / 'ep64-t4'
    state.mkdir(exist_ok=True)
    (state / 'env_list.json').write_text(json.dumps(inventory), encoding='utf-8')
    with Gateway() as gateway:
        def probe(host):
            try:
                result = gateway.run(host, shlex.join(['python3', '-c', REMOTE]), timeout=45)
                if result.returncode:
                    return {'host':host, 'devices':['unknown'] * 8, 'error':'REMOTE_PROBE_FAILED'}
                report = json.loads(result.stdout)
                assert len(report['devices']) == 8 and all(s in ('idle', 'busy', 'unknown') for s in report['devices'])
                return {'host':host, **report}
            except (ValueError, AssertionError, OSError, subprocess.SubprocessError):
                return {'host':host, 'devices':['unknown'] * 8, 'error':'PROBE_INDETERMINATE'}
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            hosts = list(pool.map(probe, HOSTS))
    counts = {state:sum(row['devices'].count(state) for row in hosts) for state in ('idle', 'busy', 'unknown')}
    report = {'checked_at':datetime.datetime.now(datetime.timezone.utc).isoformat(), 'counts':counts, 'hosts':hosts}
    (state / 'preflight.json').write_text(json.dumps(report), encoding='utf-8')
    print(json.dumps(report))
    if counts['unknown']:
        sys.exit('NPU_STATE_INDETERMINATE')


if __name__ == '__main__':
    main()
