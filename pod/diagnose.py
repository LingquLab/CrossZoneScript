"""Read saved r04 worker diagnostics and report trace completeness without starting NPU work."""
import argparse
import json
from pathlib import Path
from prepare import jump
from check_pod import REMOTE_PROBE_SOURCE

NODE=r"""
import json,re
from pathlib import Path
root=Path('/dev/shm/dispatch-3a04090e-70928a479-p01')
run=root/'dispatch-3a04090e-r04'
text=(run/'worker.log').read_text(errors='replace')
lines=text.splitlines()
selected=[]
for line in lines:
    if re.search(r'(Traceback|Error|error:|Exception|File ".+\.py"|\.hpp:\d|\.asc:\d|Assertion|assert |HCOMM|Hccl|URMA)',line):
        clean=re.sub(r'\[rank\d+\]:\s*','',line)
        if clean not in selected:
            selected.append(clean[:340])
print(json.dumps(dict(node=INDEX,errors=selected[-32:],
                      epochs=len(list((run/'results').glob('epoch-*.json'))),
                      exit=json.loads((run/'exit.json').read_text()))))
"""
REMOTE=r"""
def read(i):
    host=inventory['environments'][i]['host']
    p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=6','root@'+host,
                      'docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -B -'],
                     input='INDEX='+repr(i)+'\n'+NODE,capture_output=True,text=True,timeout=25)
    if p.returncode:
        return dict(node=i,error='READ_FAILED')
    return json.loads(p.stdout)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    print(json.dumps(list(pool.map(read,range(8)))))
"""
if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('--args-file',required=True)
    args=json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))
    prefix=REMOTE_PROBE_SOURCE.split('report = check_targets(parse_config_data(inventory), 8)')[0]
    print(json.dumps(jump(args,prefix+'NODE='+repr(NODE)+'\n'+REMOTE,55)))
