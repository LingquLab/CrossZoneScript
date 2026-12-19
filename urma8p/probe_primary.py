# Copyright (c) 2026 TileXR Project.
# 读取指定构建的保存日志并只读探测已授权主环境，区分 SSH 故障与远端目录状态。
import argparse
import hashlib
import json
from pathlib import Path
import shlex
import subprocess

parser=argparse.ArgumentParser()
parser.add_argument('--args-file',required=True)
args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
revision=args['revision']
assert revision=='5f16f81befb34e08111852e2a9532929a0f0db4b'
root=Path.cwd()
log=root/('operations-'+revision[:12])/'build-meta-default'/'remote-directory.log'
archive=root/('candidate-'+revision[:12]+'.tar.gz')
lines=log.read_text(encoding='utf-8',errors='replace').splitlines() if log.is_file() else []
markers=('error','denied','timed out','timeout','refused','reset','closed','exists','resolve','unreachable','failed','route')
errors=[line[:500] for line in lines if any(word in line.lower() for word in markers)
        and not any(word in line.lower() for word in ('private key','password=','secret=','token='))]
print(json.dumps(dict(stage='saved_build_boundary',diagnostic_completed=True,log_exists=log.is_file(),
    error_excerpt=errors[:5],archive_exists=archive.is_file(),
    archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest() if archive.is_file() else None)),flush=True)
key=Path('D:/work/盘古训练关键问题/pem/public_huabei3_fp8.pem')
assert key.is_file()
remote_root='/home/ma-user/modelarts/user-job-dir/clock/urma8p-'+revision[:12]
code='''import json,platform,subprocess
from pathlib import Path
root=Path(REMOTE_ROOT)
query=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=12)
print(json.dumps(dict(stage='primary_readonly_state',hostname=platform.node(),arch=platform.machine(),
 root_exists=root.is_dir(),source_exists=(root/'source').is_dir(),archive_exists=(root/'candidate.tar.gz').is_file(),
 build_log_exists=(root/'build.log').is_file(),manifest_exists=(root/'build-manifest.json').is_file(),
 device_query_exit=query.returncode,idle_device_count=query.stdout.count('No running processes found in NPU') if query.returncode==0 else None)))
'''.replace('REMOTE_ROOT',repr(remote_root))
argv=['ssh','-T','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=yes',
      '-o','ConnectTimeout=10','-o','ConnectionAttempts=1','-i',str(key),'-p','32682',
      'root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com','python3 -']
try:
    result=subprocess.run(argv,input=code,capture_output=True,text=True,timeout=30)
    values=[]
    for line in result.stdout.splitlines():
        try: value=json.loads(line)
        except ValueError: continue
        if isinstance(value,dict) and value.get('stage')=='primary_readonly_state': values.append(value)
    print(json.dumps(dict(stage='primary_ssh_probe',diagnostic_completed=True,ssh_exit=result.returncode,
        observations=values,error_excerpt=result.stderr[-900:] if result.returncode else '')),flush=True)
except subprocess.TimeoutExpired:
    print(json.dumps(dict(stage='primary_ssh_probe',diagnostic_completed=True,status='SSH_TIMEOUT',seconds=30)),flush=True)
