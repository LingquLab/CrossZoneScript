import concurrent.futures,json,os,shlex,shutil,subprocess
from pathlib import Path
native=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe'
ssh=str(native) if native.is_file() else shutil.which('ssh')
code="""import json,subprocess
from pathlib import Path
r=Path('/home/codex-megamoe-ep64-843-20261214')
print(json.dumps(dict(runtime=(r/'runtime/source/deep_gemm').is_dir(),compiler=(r/'runtime/compiler-runtime').is_dir(),build_receipts=[str(p.relative_to(r)) for p in r.glob('*ready*.json')],processes=subprocess.run(['pgrep','-fc','torch.distributed.run|benchmark.py|packet_litmus'],capture_output=True,text=True).stdout.strip())))
"""
def one(n):
 alias='ep64-'+str(n)
 p=subprocess.run([ssh,'-T','-o','BatchMode=yes','-o','ConnectTimeout=10',alias,'docker exec deepep_test python3 -c '+shlex.quote(code)],capture_output=True,text=True,timeout=40)
 Path(alias+'.stdout').write_text(p.stdout);Path(alias+'.stderr').write_text(p.stderr)
 return dict(alias=alias,exit=p.returncode,data=json.loads(p.stdout.splitlines()[-1]) if p.returncode==0 else None)
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool: rows=list(pool.map(one,range(57,65)))
print(json.dumps(dict(hosts=rows,npu_workload_started=False)))
assert all(r['exit']==0 and r['data']['runtime'] for r in rows)
