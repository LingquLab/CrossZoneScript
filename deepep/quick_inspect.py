"""Read saved quick-attempt evidence; do not restart builds or tests."""
import concurrent.futures
import json
import pathlib
import re
import shlex
import quick_config
quick_config.configure()
from common import BASE,HOSTS,LOGS,emit,ssh
for directory in (pathlib.Path('runs/quick-83e4ce0-ep32-perf/1/execution'), LOGS):
    if not directory.exists():
        continue
    for path in sorted(directory.iterdir()):
        if path.suffix not in ('.json','.stderr','.log') or not path.is_file():
            continue
        text=path.read_text(encoding='utf-8',errors='replace')
        if path.suffix=='.json':
            emit({'saved_status':path.name,'value':json.loads(text)})
        else:
            errors=[line.strip()[:700] for line in text.splitlines() if re.search(r'\b\w*(?:Error|Exception)\b|error:|AssertionError|timed out',line)]
            if errors:
                emit({'saved_log':path.name,'errors':errors[-8:]})
code='''import json,pathlib,re,subprocess
b=pathlib.Path(BASE_VALUE)
for name in ('quick-wheel.stderr','quick-install.stderr','quick-fetch.stderr','quick-checkout.stderr','quick-perf-test.stderr','quick-perf-test.stdout'):
 p=b/name
 if p.exists():
  lines=p.read_text(errors='replace').splitlines()
  errors=[x.strip()[:700] for x in lines if re.search(r'\\b\\w*(?:Error|Exception)\\b|error:|timed out|FAILED:',x)]
  print(json.dumps({'log':name,'bytes':p.stat().st_size,'errors':errors[-10:]}))
for name in ('quick-wheel-result.json','quick-perf-test-receipt.json','quick-perf-test-result.json'):
 p=b/name
 if p.exists():
  v=json.loads(p.read_text());v.pop('command',None)
  print(json.dumps({'record':name,**v}))
r=subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=30)
print(json.dumps({'npu_status_exit':r.returncode,'idle_npu_ids':sorted({int(x) for x in re.findall(r'No running processes found in NPU\\s+(\\d+)',r.stdout)})}))
'''.replace('BASE_VALUE',repr(BASE))
def inspect(host):
    output=ssh(host,'/usr/bin/python3 -c '+shlex.quote(code),'quick-diagnostics-'+host.rsplit('.',1)[1],60)
    for line in output.splitlines():
        emit({'host':host,**json.loads(line)})
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    list(pool.map(inspect,HOSTS))
