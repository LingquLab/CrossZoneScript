"""只读查询已下发的周版本 EP64 回执和本轮节点进度，不启动或重试测试。"""
import concurrent.futures
import json
from pathlib import Path
import re
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
HOSTS = ['141.61.54.180', '141.61.54.176', '141.61.54.172', '141.61.54.168',
         '141.61.54.220', '141.61.54.216', '141.61.54.212', '141.61.54.208']
NODE = r'''
import json
from pathlib import Path
output=Path('/home/c00996840/ai/exp/run')/RUN_ID
owner_path=output/'node-owner.json'
done_path=output/'node-result.json'
owner=json.loads(owner_path.read_text()) if owner_path.is_file() else {}
done=json.loads(done_path.read_text()) if done_path.is_file() else {}
rows=[]
read_errors=0
for path in output.glob('rank-*.json'):
 try: rows.append(json.loads(path.read_text()))
 except (OSError,ValueError):read_errors+=1
pid=owner.get('torchrun_pid')
alive=(Path('/proc')/str(pid)).exists() if isinstance(pid,int) else None
print(json.dumps(dict(owner_record_found=bool(owner),node_result_found=bool(done),
 torchrun_process_present=alive,node_status=done.get('status',owner.get('status')),node_stage=done.get('stage',owner.get('stage')),node_error=done.get('reason'),
 ranks_reported=len(rows),rank_stages=sorted({r['stage'] for r in rows}),
 completed_ranks=sum(r.get('status')=='passed' for r in rows),
 cleanup_completed=sum(r.get('cleanup_completed') is True for r in rows),
 measured_samples=sum(s.get('phase')=='measured' for r in rows for s in r.get('samples',[])),
 snapshot_read_errors=read_errors)))
'''


def main():
    receipt = ROOT / 'run/scripts/dispatch-ab-ep64-weekly93-result.json'
    latest = ROOT / 'run/scripts/dispatch-ab-ep64-weekly93-port-range-result.json'
    if latest.is_file():
        receipt = latest
    report = dict(status='passed', read_only=True, receipt_found=receipt.is_file(),
                  tests_restarted=False, processes_terminated=False, blue_hosts_used=False)
    if not receipt.is_file():
        print(json.dumps(report))
        return 0
    saved = json.loads(receipt.read_text())
    run_id = saved['run_id']
    assert re.fullmatch(r'dispatch-ab-ep64-weekly93-[0-9_]+', run_id)
    report['controller'] = {key:saved[key] for key in ('status', 'stage', 'run_id', 'tests_started', 'npu_tests_run',
        'failed_stage', 'reason', 'ranks_reported', 'ranks_passed', 'cleanup_completed', 'all_64_devices_idle_after',
        'metrics_file', 'log_dir') if key in saved}
    report['controller']['completion_recorded'] = saved.get('status') == 'passed' or 'failed_stage' in saved
    def one(host):
        argv = ['python3', '-B', '-'] if host == HOSTS[0] else [
            'ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', 'root@' + host, 'python3 -B -']
        try:
            p = subprocess.run(argv, input=('RUN_ID=' + repr(run_id) + '\n' + NODE).encode(),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30)
            assert p.returncode == 0
            return dict(host=host, inspection_complete=True, **json.loads(p.stdout))
        except Exception as exc:
            return dict(host=host, inspection_complete=False, error_type=type(exc).__name__)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        report['hosts'] = list(pool.map(one, HOSTS))
    complete = all(r['inspection_complete'] for r in report['hosts'])
    report.update(status='passed' if complete else 'failed', inspection_complete=complete)
    print(json.dumps(report))
    return 0 if complete else 1


if __name__ == '__main__':
    raise SystemExit(main())
