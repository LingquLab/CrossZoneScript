"""等待已知夜间回归释放65和66，再运行已授权的16p验证。"""
import argparse
import concurrent.futures
import json
from pathlib import Path
import time

from direct_ssh import DirectSSH
from session_ssh import HELPER


RESOURCE_QUERY = r'''
import concurrent.futures,json,pathlib,re,shutil,subprocess
def card(i):
    p=subprocess.run([shutil.which('npu-smi') or '/usr/local/sbin/npu-smi','info','-t','proc-mem','-i',str(i)],
                     capture_output=True,text=True,timeout=12)
    busy=bool(re.search(r'Process id\s*:\s*\d+',p.stdout))
    idle=p.returncode==0 and 'No process in device.' in p.stdout and not busy
    return dict(device=i,idle=idle)
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
    cards=list(pool.map(card,range(8)))
active_regression=False
if all(row['idle'] for row in cards):
    processes=subprocess.check_output(['ps','-eo','pid=,args='],timeout=10).decode(errors='replace')
    for row in processes.splitlines():
        if 'worker.py' not in row:
            continue
        pid=row.split(None,1)[0]
        try:
            cwd=str((pathlib.Path('/proc')/pid/'cwd').resolve(strict=True))
        except OSError:
            continue
        if '/experiments/flash-ep64-regression-d488218/' in cwd:
            active_regression=True
            break
print(json.dumps(dict(all_idle=all(row['idle'] for row in cards),cards=cards,
                      regression_worker_active=active_regression,npu_workloads_started=False)))
'''


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True,
                        help='配置hosts及wait_seconds、poll_seconds、idle_confirmations，默认900、15、2')
    args=parser.parse_args()
    config=json.loads(args.args_file.read_text(encoding='utf-8'))
    hosts=config.get('hosts',['7.248.102.65','7.248.102.66'])
    assert hosts==['7.248.102.65','7.248.102.66']
    budget=int(config.get('wait_seconds',900))
    interval=int(config.get('poll_seconds',15))
    confirmations=int(config.get('idle_confirmations',2))
    assert 1<=budget<=1800 and 5<=interval<=60 and 2<=confirmations<=6
    deadline=time.monotonic()+budget
    stable=0
    poll=0
    with DirectSSH(args.args_file.parent/'wait-logs',HELPER) as ssh:
        while time.monotonic()<deadline:
            poll+=1
            def query(item):
                i,host=item
                return ssh.run(host,RESOURCE_QUERY,f'poll-{poll}-node{i}',timeout=35)
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
                rows=list(pool.map(query,enumerate(hosts)))
            ready=all(row.get('status')=='queried' and row.get('all_idle') and
                      not row.get('regression_worker_active') for row in rows)
            stable=stable+1 if ready else 0
            state=dict(poll=poll,stable_idle_checks=stable,hosts=rows,updated=time.time())
            (args.args_file.parent/'resource-wait.json').write_text(json.dumps(state,indent=2))
            if stable>=confirmations:
                break
            time.sleep(min(interval,max(0,deadline-time.monotonic())))
        else:
            raise RuntimeError('NPU window unavailable within wait budget; see resource-wait.json')
    print(json.dumps(dict(resource_window='ready',polls=poll)),flush=True)
    from run_ep16_direct import main as run_ep16
    run_ep16()


if __name__=='__main__':
    main()
