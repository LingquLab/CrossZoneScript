"""Diagnose one occupancy query on each host, without changing workloads."""
import concurrent.futures
import json
import pathlib
import subprocess

from ssh_login import is_selected_green, ssh_options

if not is_selected_green():
    print('{"selected":false}')
    raise SystemExit(0)
remote = r'''
import json,subprocess,time
started=time.monotonic()
try:
 p=subprocess.run(['npu-smi','info','-t','proc-mem','-i','0'],capture_output=True,text=True,timeout=20)
 diagnostics=[line.strip()[:100] for line in (p.stdout+p.stderr).splitlines() if any(x in line.lower() for x in ('fail','error','invalid','busy','permission','device is','not support'))]
 print(json.dumps({'exit':p.returncode,'seconds':round(time.monotonic()-started,2),'idle':p.returncode==0 and 'No process in device.' in p.stdout,'process_field':'Process id' in p.stdout,'diagnostic':diagnostics[:1],'stdout_bytes':len(p.stdout.encode()),'stderr_bytes':len(p.stderr.encode())}))
except subprocess.TimeoutExpired:print(json.dumps({'timeout_s':20}))
'''


def query(host):
    shell = '. /usr/local/Ascend/ascend-toolkit/latest/set_env.sh\n'
    shell += "python3 - <<'PY'\n" + remote + '\nPY\n'
    p = subprocess.run(['ssh', *ssh_options(), 'root@' + host, 'bash', '-s'],
                       input=shell.encode(), capture_output=True, timeout=40)
    pathlib.Path('ep32-device-query-' + host + '.log').write_bytes(p.stdout + p.stderr)
    assert p.returncode == 0
    return {'host':host, **json.loads(p.stdout)}


with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    results = list(pool.map(query, ['90.90.93.86','90.90.93.83']))
output = json.dumps({'queries':results}, separators=(',', ':'))
assert len(output.encode()) <= 650
print(output)
