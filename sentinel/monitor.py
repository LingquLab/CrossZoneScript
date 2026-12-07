"""通过指定 SSH 入口只读监测八张卡，连续两次空闲时提前返回。"""
import argparse
import json
from pathlib import Path
import shlex
import shutil
import subprocess


parser = argparse.ArgumentParser()
parser.add_argument('--args-file', required=True, type=Path)
args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
key = Path(args['key'])
assert key.is_file()
seconds = int(args.get('seconds', 120))
assert 10 <= seconds <= 600
remote = r'''import json,re,subprocess,time
end=time.monotonic()+SECONDS
samples=0
consecutive=0
last={'status':'unknown'}
while time.monotonic()<end:
    try:
        p=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=12)
        present={int(x) for x in re.findall(r'^\|\s*(\d+)\s*\|\s*Ascend950',p.stdout,re.M)}
        idle={int(x) for x in re.findall(r'No running processes found in NPU (\d+)\b',p.stdout)}
        valid=p.returncode==0 and present==set(range(8))
        last={'status':'idle' if valid and idle==present else 'busy' if valid else 'unknown',
              'idle_devices':sorted(idle) if valid else [],
              'occupied_devices':sorted(present-idle) if valid else []}
        samples+=1
        consecutive=consecutive+1 if last['status']=='idle' else 0
        if consecutive>=2:
            break
    except (OSError,subprocess.TimeoutExpired):
        last={'status':'unknown'}
        consecutive=0
    time.sleep(5)
last.update(samples=samples,consecutive_idle=consecutive,npu_tests_started=False)
print(json.dumps(last))
'''.replace('SECONDS', str(seconds))
command = [shutil.which('ssh'), '-n', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=no',
           '-o', 'ConnectTimeout=12', '-i', str(key), '-p', str(args['port']),
           args['user'] + '@' + args['host'], 'python3 -c ' + shlex.quote(remote)]
result = subprocess.run(command, capture_output=True, timeout=seconds + 45)
assert result.returncode == 0, 'Read-only occupancy monitoring SSH failed'
print(json.dumps(json.loads(result.stdout.decode('utf-8').splitlines()[-1])))
