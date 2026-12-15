import argparse,json,re,sys
from pathlib import Path
from prepare import jump,REMOTE_PROBE_SOURCE,HERE
parser=argparse.ArgumentParser()
parser.add_argument('--args-file')
a=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
assert re.fullmatch('dispatch-3a04090e-f[0-9]{2}',a['run'])
assert a['root']=='/dev/shm/dispatch-3a04090e-825eb9fe3-fused01'
cfg={k:a[k] for k in ['root','run']}
prefix=REMOTE_PROBE_SOURCE.split('report = check_targets(parse_config_data(inventory), 8)')[0]
script='cfg='+repr(cfg)+'\n'+(HERE/'fused_ownership.py').read_text(encoding='utf8')
remote="""
from collections import Counter
def read(i):
    p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=6','root@'+inventory['environments'][i]['host'],'python3 -'],input=script,capture_output=True,text=True,timeout=30)
    return json.loads(p.stdout) if p.returncode==0 else ['unknown']*8
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    print(json.dumps(dict(Counter(state for row in pool.map(read,range(8)) for state in row))))
"""
result=jump(a,prefix+'script='+repr(script)+'\n'+remote,65)
print(json.dumps(result))
assert sum(result.values())==64
