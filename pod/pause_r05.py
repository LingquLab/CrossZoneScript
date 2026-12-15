"""Disarm only the cancelled Dispatch run and verify its process tags twice."""
import argparse
import json
from pathlib import Path
import sys
from check_pod import REMOTE_PROBE_SOURCE
from prepare import jump

NODE = """
root=Path('/dev/shm/dispatch-3a04090e-70928a479-p01')
run='dispatch-3a04090e-r05'
assert (root/'revision.txt').read_text().strip()=='70928a4793dbf891026184bfb15fbfc80f596ae8'
out=root/run
assert not out.is_symlink()
out.mkdir(exist_ok=True)
(out/'stop').touch()
before=len(owned(root,run))
cleanup(root,run)
time.sleep(2)
print(json.dumps(dict(before=before,remaining=len(owned(root,run)),stop=(out/'stop').is_file(),
                      launched=(out/'owned.json').is_file())))
"""
JUMP = """
def pause(i):
    host=inventory['environments'][i]['host']
    try:
        p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=6',
                          'root@'+host,'docker exec -i deepep_test /usr/local/python3.12.13/bin/python3 -B -'],
                         input=node,text=True,capture_output=True,timeout=30)
        if p.returncode==0:
            return json.loads(p.stdout.strip().splitlines()[-1])
    except Exception:
        pass
    return dict(stop=False)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    print(json.dumps(list(pool.map(pause,range(8)))))
"""
if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    node=Path(__file__).with_name('worker.py').read_text(encoding='utf-8').split('def worker(c):')[0]+NODE
    prefix=REMOTE_PROBE_SOURCE.split('report = check_targets(parse_config_data(inventory), 8)')[0]
    rows=jump(args,prefix+'node='+repr(node)+'\n'+JUMP,55)
    ok=len(rows)==8 and all(r['stop'] and r['remaining']==0 for r in rows)
    print(json.dumps(dict(run='dispatch-3a04090e-r05',paused=ok,nodes=rows)),file=sys.stdout if ok else sys.stderr)
    sys.exit(0 if ok else 1)
