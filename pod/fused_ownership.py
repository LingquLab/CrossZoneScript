"""Match host-side device PIDs against this run's recorded, live container ranks."""
import concurrent.futures,json,pathlib,re,subprocess
from pathlib import Path
def run_command(argv):
    return subprocess.check_output(argv,timeout=8,stderr=subprocess.DEVNULL,text=True)
def identity():
    init=int(run_command(['docker','inspect','--format','{{.State.Pid}}','deepep_test']))
    root=Path('/proc')/str(init)/'root'/cfg['root'].lstrip('/')/cfg['run']
    ranks={int(x.name.split('-')[-1]) for x in root.glob('cpu-ready-*')}
    return (Path('/proc')/str(init)/'ns/pid').stat().st_ino,ranks
ns,ranks=identity()
def probe(i):
    try:
        s=run_command(['/usr/local/sbin/npu-smi','info','-t','proc-mem','-i',str(i)])
        ids=re.findall(r'(?im)Process id\s*:\s*(\d+)',s)
        if not ids:
            return 'idle' if ('No process in device.' in s or re.search(r'NPU ID\s*:\s*'+str(i)+r'\b',s)) else 'unknown'
        states=set()
        for pid in set(ids):
            p=Path('/proc')/pid
            start=(p/'stat').read_text().rsplit(')',1)[1].split()[19]
            inside=(p/'ns/pid').stat().st_ino==ns
            inner=int(next(l for l in (p/'status').read_text().splitlines() if l.startswith('NSpid:')).split()[-1])
            tagged={('MEGAMOE_TEST_ROOT='+cfg['root']).encode(),('MEGAMOE_TEST_RUN_ID='+cfg['run']).encode()}.issubset((p/'environ').read_bytes().split(b'\0'))
            same=inside and inner in ranks
            if start!=(p/'stat').read_text().rsplit(')',1)[1].split()[19]:
                return 'unknown'
            states.add('owned' if tagged and same else 'tag_only' if tagged else 'rank_only' if same else 'other_in_container' if inside else 'other_namespace')
        return '+'.join(sorted(states))
    except Exception:
        return 'unknown'
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    print(json.dumps(list(pool.map(probe,range(8)))))
