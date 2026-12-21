"""在 79 复用冒烟构建运行四档正式测试，只返回限定字段。"""
from pathlib import Path
import json
import subprocess
program=Path(__file__).with_name('mem_packet79_formal_remote.py').read_bytes()
command="bash -lc 'source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1; python3 -'"
try:
    p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','ServerAliveInterval=10',
                      'root@90.90.93.79',command],input=program,capture_output=True,timeout=1150)
    if p.returncode:
        print(json.dumps({'passed':False,'phase':'ssh','ssh_exit':p.returncode}))
    else:
        result=json.loads(p.stdout.decode(errors='replace').splitlines()[-1])
        print(json.dumps(result))
except Exception as exc:
    print(json.dumps({'passed':False,'phase':'green-ssh','error':type(exc).__name__}))
