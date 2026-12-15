import whresume,whfan,time,re,subprocess
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
w=whresume.w
def category(data):
    return [k for k in ('connection refused','timed out','connection reset','connection closed','verification failed','permission denied','not found','unreachable','broken pipe','could not resolve','no route') if k in data.lower()] or ['unknown']
log=(Path.cwd()/'runs/whcl5-fan/1/execution/stdout.log').read_text(errors='replace')
for tag in re.findall(r'^batch (host-[0-9a-f]{8})$',log,re.M):
    for f in (w.r.parent/tag).glob('failure[0-3]'):
        print('prior',f.name,category(f.read_text(errors='replace')),flush=True)
def probe(i):
    try:
        a=w.ns['cloud'](i,'hostname && npu-smi info',capture_output=True,timeout=35)
    except subprocess.TimeoutExpired:return ['timeout']
    if a.returncode:return category((a.stderr+a.stdout).decode(errors='ignore'))
    lines=a.stdout.decode(errors='ignore')
    if 'hyperinstance-whcl5-%05d'%[7,2,8,1][i] not in lines.splitlines():return ['identity mismatch']
    return [lines.lower().count('no running processes'),lines.count(' OK ')]
def ready():
    for attempt in range(3):
        states=[probe(0)]
        if states[0]==[8,8]:
            with ThreadPoolExecutor(3) as pool:states.extend(pool.map(probe,[1,2,3]))
        print('check',attempt,states,flush=True)
        if states==[[8,8]]*4:return True
        if any(k in row for row in states for k in ('identity mismatch','verification failed','permission denied')):return False
        if attempt<2:time.sleep(20)
    return False
whresume.ready=ready
whfan.main()
