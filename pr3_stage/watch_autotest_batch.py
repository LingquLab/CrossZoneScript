"""64p外部autotest批次观察：短周期观察并发现整批收尾依据，不启动任何NPU测试。"""
import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import sys
import time

from run_queued64_full import SOURCE_SHA,literal_assignments


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--args-file',type=Path,required=True,help='显式JSON：observe_seconds默认120、60～600；interval_seconds默认60、30～60；stop_at_epoch可选，绝对截止时间，默认仅使用观察时长；compact_stdout默认false，开启后省略目录、旧失败栈和进程路径。固定57–64，仅观察指定批次和卡占用。')
    args=p.parse_args();config=json.loads(args.args_file.read_text(encoding='utf-8'))
    assert set(config)<= {'observe_seconds','interval_seconds','stop_at_epoch','compact_stdout'}
    seconds=config.get('observe_seconds',120);interval=config.get('interval_seconds',60)
    assert type(seconds) is int and 60<=seconds<=600 and type(interval) is int and 30<=interval<=60
    stop_at=config.get('stop_at_epoch')
    assert stop_at is None or type(stop_at) is int
    compact_stdout = config.get('compact_stdout', False)
    assert type(compact_stdout) is bool
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    source=(runs/'pr3-green64-full-main-matrix-20261213/3/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(source.encode()).hexdigest()==SOURCE_SHA
    resource=literal_assignments(source)['RESOURCE_CODE']
    remote=Path(__file__).with_name('inspect_autotest_batch_remote.py').read_text(encoding='utf-8')
    compile(remote,'autotest-batch-remote','exec')
    sys.path.insert(0,str(runs/'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64'))
    import direct_ssh
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    hosts=['7.248.102.'+str(i) for i in range(57,65)]
    direct_ssh.PORTS.update({h:22 for h in hosts})
    observations=[];deadline=time.monotonic()+seconds
    with direct_ssh.DirectSSH(output/'batch-watch-logs',HELPER) as ssh:
        while True:
            if stop_at is not None and time.time() >= stop_at:
                break
            poll=len(observations)+1
            def query(host):
                prefix='HOST='+repr(host)+'\nRESOURCE_CODE='+repr(resource)+'\n'
                timeout=60 if stop_at is None else max(1,min(60,int(stop_at-time.time())))
                return ssh.run(host,remote_script(remote,prefix),f'batch-{poll}-'+host.rsplit('.',1)[1],timeout=timeout)
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:nodes=list(pool.map(query,hosts))
            if stop_at is not None and time.time() >= stop_at and not all(n.get('status')=='queried' for n in nodes):
                break
            assert all(n.get('status')=='queried' for n in nodes),'watch query unavailable; do not release resume gate'
            row=dict(poll=poll,nodes=nodes)
            observations.append(row)
            (output/'batch-watch-state.json').write_text(json.dumps(dict(stage='OBSERVING_BATCH_COMPLETION_BOUNDARY',
                npu_workloads_started=False,resume_gate_open=False,last_observation=row),indent=2)+'\n',encoding='utf-8')
            if time.monotonic()>=deadline:break
            delay=min(interval,max(0,deadline-time.monotonic()))
            if stop_at is not None:delay=min(delay,max(0,stop_at-time.time()))
            time.sleep(delay)
    latest_nodes=observations[-1]['nodes'] if observations else []
    report=dict(status='PASS',purpose='bounded batch observations collected; NOT batchcompletion or workload PASS',
        npu_workloads_started=False,resume_gate_open=False,polls=len(observations),
        observation_summaries=[dict(poll=o['poll'],busy_devices=sum(n['busy_devices'] for n in o['nodes']),
            matching_processes=sum(n['matching_process_count'] for n in o['nodes'])) for o in observations],
        master_detail=latest_nodes[0] if latest_nodes else None,
        nodes=[{k:n[k] for k in ('host','observed_utc','all_idle','busy_devices','device_query_uncertain','matching_process_count','process_scan_uncertain')} for n in latest_nodes],
        next_step='Use observed scheduler/status evidence to pin entirebatch completion rule before extended watch/resume; no idle-only launch')
    if stop_at is not None:
        report.update(stop_at_epoch=stop_at, cutoff_reached=time.time()>=stop_at)
    if compact_stdout and report['master_detail'] is not None:
        master = report['master_detail']
        report['master_detail'] = {
            'matching_processes': [
                dict(pid=proc['pid'], parent_pid=proc['parent_pid'], executable=proc['executable'],
                     script_names=[Path(path).name for path in proc['script_paths']])
                for proc in master['matching_processes']
            ],
            'status_candidate_count': len(master['status_candidates']),
        }
    (output/'batch-watch-observations.json').write_text(json.dumps(observations,indent=2)+'\n',encoding='utf-8')
    assert len(json.dumps(report).encode())<55000
    print(json.dumps(report),flush=True)


if __name__=='__main__':main()
