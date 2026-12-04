"""180 协调八机只读占用归属检查，不清理、不重启测试。"""
import concurrent.futures
import datetime
import json
from pathlib import Path
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
HOSTS = ['141.61.54.180', '141.61.54.176', '141.61.54.172', '141.61.54.168',
         '141.61.54.220', '141.61.54.216', '141.61.54.212', '141.61.54.208']


def main():
    weekly = globals().get('WEEKLY93_INSPECTION', False)
    name = 'dispatch-ab-smoke8-weekly93-result.json' if weekly else 'clock-ep64-cxx17-run-result.json'
    previous = json.loads((ROOT / 'run/scripts' / name).read_text())
    expected_stage = 'final_launch_occupancy' if weekly else 'preflight_occupancy'
    assert previous['status'] == 'failed' and previous['failed_stage'] == expected_stage
    assert previous['tests_started'] is False and previous['npu_tests_run'] is False
    if weekly:
        assert previous['single_device_jit_compile_load_passed']
        assert previous['cann_root'] == previous['runtime_cann_root'] == '/home/c00996840/pkg/cann-9.3.0'
    stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    folder = ROOT / 'run/scripts' / (('weekly93-occupant-inspection-' if weekly else 'clock-occupant-inspection-') + stamp)
    folder.mkdir()
    def one(host):
        argv = ['python3', '-B', '-'] if host == HOSTS[0] else [
            'ssh', '-T', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10', 'root@' + host, 'python3 -B -']
        with (folder / (host + '.log')).open('wb') as log:
            try:
                prefix = ''
                if weekly:
                    prefix = ('OWNED_PATHS=' + repr([str(ROOT / '.exp-validation/dispatch-ab-weekly93'), previous['output']]) + '\n')
                p = subprocess.run(argv, input=(prefix + OCCUPANT_SOURCE).encode(), stdout=subprocess.PIPE,
                                   stderr=log, timeout=65)
                log.write(p.stdout)
                assert p.returncode == 0
                data = json.loads(p.stdout)
                data['host'] = host
                return data
            except Exception as exc:
                return dict(host=host, inspection_complete=False, error_type=type(exc).__name__)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        hosts = list(pool.map(one, HOSTS))
    complete = all(h['inspection_complete'] for h in hosts)
    summary = []
    for host in hosts:
        states = {state: sum(d['state'] == state for d in host.get('devices', [])) for state in ('idle', 'busy', 'unknown')}
        processes = {p['pid']: p for d in host.get('devices', []) for p in d['processes']}
        names = sorted({p.get('process_name', 'unavailable') for p in processes.values()})
        owned = [p for p in processes.values() if p.get('belongs_to_exp_benchmark') is True]
        references = [p for p in processes.values() if p.get('references_arcvexa_checkout') is True]
        summary.append(dict(host=host['host'], inspection_complete=host['inspection_complete'], states=states,
                            occupant_count=len(processes), process_names=names,
                            exp_benchmark_pids=[p['pid'] for p in owned],
                            arcvexa_reference_pids=[p['pid'] for p in references],
                            samples=list(processes.values())[:1 if weekly else 2]))
    report = dict(status='passed' if complete else 'failed', inspection_complete=complete, read_only=True,
                  prior_run_id=previous['run_id'], hosts=summary, log_dir=str(folder),
                  npu_tests_restarted=False, processes_terminated=False)
    if weekly:
        output = Path(previous['output'])
        assert output.parent == ROOT / 'run'
        report.update(blue_hosts_used=False, prior_torchrun_started='torchrun_pid' in previous,
            saved_rank_results=len(list(output.glob('rank-*.json'))),
            prior_single_device_jit_passed=previous['single_device_jit_compile_load_passed'])
    (folder / 'full-results.json').write_text(json.dumps(hosts, indent=2), encoding='utf-8')
    (folder / 'summary.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    return 0 if complete else 1


if __name__ == '__main__':
    raise SystemExit(main())
