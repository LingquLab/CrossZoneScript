"""用户显式启动后按拓扑同步运行258项；每批保留结果，失败清理后继续下一批。"""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import re
import time

from pod_transport import PodTransport


def main(args):
    revision, run_id = args['revision'], args['run_id']
    assert re.fullmatch('[0-9a-f]{40}', revision)
    assert re.fullmatch('[A-Za-z0-9_.-]{1,64}', run_id)
    work = Path.cwd() / ('dispatch-nightly-' + run_id)
    if args.get('action') == 'status':
        print((work / 'summary.json').read_text() if (work / 'summary.json').is_file() else '{"status":"NOT_FOUND"}')
        return 0
    assert args.get('start') is True, 'PREPARED_PAUSED_USE_EXPLICIT_START'
    work.mkdir(exist_ok=True)
    assert not (work / 'summary.json').exists(), 'RUN_ID_ALREADY_USED'
    lock = os.open(work / 'active.lock', os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(lock)
    report = dict(revision=revision, run_id=run_id, status='PREFLIGHT', expected_cases=258,
                  cases_passed=0, cases_failed=0, cases_pending=258, npu_test_run=False, batches=[], metrics={})
    passed, failed, planned = set(), set(), set()
    transport = PodTransport(args, work)
    body = Path(__file__).with_name('remote_dispatch_control.py').read_text()
    active = None

    def save():
        report.update(passed_cases=sorted(passed), failed_cases=sorted(failed),
                      cases_passed=len(passed), cases_failed=len(failed), cases_pending=258-len(passed | failed),
                      updated_at=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()))
        temporary = work / 'summary.tmp'
        temporary.write_text(json.dumps(report, indent=2))
        temporary.replace(work / 'summary.json')

    def call(node, action, extra=None, budget=60):
        config = dict(revision=revision, run_id=run_id, node=node, action=action, seed=transport.hosts[0])
        config.update(extra or {})
        row = transport.call(node, 'CONFIG=' + repr(config) + '\n' + body, budget, action)
        if row.get('revision') != revision or row.get('run_id') != run_id:
            return dict(node=node, status='UNKNOWN', reason=row.get('reason', 'IDENTITY_NOT_VERIFIED'))
        return row

    def calls(nodes, action, extra=None, budget=60):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            return list(pool.map(lambda node: call(node, action, extra, budget), nodes))

    def idle(nodes):
        consecutive = 0
        deadline = time.monotonic() + args.get('idle_wait_seconds', 28800)
        while time.monotonic() < deadline:
            started = time.monotonic()
            rows = calls(nodes, 'gate', budget=30)
            consecutive = consecutive + 1 if all(row.get('all_idle') for row in rows) else 0
            report.update(status='WAITING_IDLE', consecutive_idle=consecutive,
                          gate_nodes=[{'node':row['node'], 'all_idle':row.get('all_idle', False), 'reason':row.get('reason')} for row in rows])
            save()
            if consecutive >= 2:
                return True
            time.sleep(max(0, min(5 - (time.monotonic()-started), deadline-time.monotonic())))
        return False

    try:
        save()
        stage = json.loads((Path.cwd() / ('basic-cluster-stage-' + revision[:12]) / 'summary.json').read_text())
        assert stage['status'] == 'PASS' and stage['revision'] == revision
        ready = calls(range(8), 'nightly_prepare', {'artifacts':stage['nodes'][0]['artifacts']}, 150)
        report['preflight'] = ready
        if not all(row.get('status') == 'PASS' and row.get('nightly_cases') == 258 for row in ready):
            raise RuntimeError('NIGHTLY_PREFLIGHT_FAILED')
        plan = call(0, 'nightly_plan')
        if plan.get('status') != 'PASS':
            raise RuntimeError('NIGHTLY_PLAN_FAILED')
        phases = plan['phases']
        planned = set().union(*(set(names) for phase in phases.values() for names in phase['groups'].values()))
        assert len(planned) == 258 and sum(len(names) for p in phases.values() for names in p['groups'].values()) == 258
        resume = args.get('resume_run_id')
        if resume:
            assert re.fullmatch('[A-Za-z0-9_.-]{1,64}', resume) and resume != run_id
            previous_root = Path.cwd() / ('dispatch-nightly-' + resume)
            previous = json.loads((previous_root / 'summary.json').read_text())
            assert previous['revision'] == revision and not (previous_root / 'active.lock').exists()
            assert len(previous.get('cleanup', [])) == 8 and all(row.get('owned_remaining') == 0 for row in previous['cleanup'])
            passed.update(previous.get('passed_cases', [])); failed.update(previous.get('failed_cases', []))
            assert not passed & failed and passed | failed <= planned
            report['metrics'].update(previous.get('metrics', {}))
        for phase_name in ('base', 'groups32', 'groups64', 'ratio', 'tails'):
            phase = phases[phase_name]
            nodes = list(range(phase['nodes']))
            for qps, names in phase['groups'].items():
                if not set(names) - passed - failed:
                    continue
                if not idle(nodes):
                    raise RuntimeError('IDLE_WAIT_EXPIRED')
                active = phase_name + '-qp' + qps.replace(':', '_')
                budget = args.get('batch_timeout_seconds', 1800)
                assert 30 <= budget <= 1800
                settings = dict(nightly_phase=phase_name, nightly_long_run=True, nodes=phase['nodes'],
                                qps=qps, attempt=active, skip_cases=sorted(passed | failed),
                                port=28800 + 8*len(report['batches']), batch_timeout_seconds=budget)
                report.update(status='LAUNCHING', active_batch=active)
                save()
                rows = []
                stopped = False
                with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                    futures = [pool.submit(call, node, 'run', settings, budget+75) for node in nodes]
                    for future in concurrent.futures.as_completed(futures):
                        row = future.result(); rows.append(row)
                        report['npu_test_run'] |= row.get('npu_test_run', False)
                        if not row.get('batch_complete', False) and not stopped:
                            calls(nodes, 'stop', {'attempt':active}, 45)
                            stopped = True
                confirmed = set.intersection(*(set(row.get('passed_cases', [])) for row in rows))
                explicit_failed = set().union(*(set(row.get('failed_cases', [])) for row in rows))
                assert confirmed | explicit_failed <= set(names)
                failed.update(explicit_failed); passed.update(confirmed-failed); passed.difference_update(failed)
                report['metrics'].update({name:data for row in rows for name,data in row.get('metrics', {}).items() if name in passed})
                report['batches'].append(dict(phase=phase_name, qps=qps, attempt=active, nodes=rows))
                cleaned = calls(range(8), 'cleanup', budget=45)
                report['cleanup'] = cleaned
                if not all(row.get('status') == 'PASS' and row.get('owned_remaining') == 0 for row in cleaned):
                    raise RuntimeError('CLEANUP_NOT_CONFIRMED')
                active = None
                report.pop('active_batch', None)
                save()
        report['status'] = 'PASS' if passed == planned else 'FAIL' if len(passed | failed) == 258 else 'INCOMPLETE'
    except BaseException as exc:
        report.update(status='FAIL', reason=str(exc)[:100] if isinstance(exc, RuntimeError) else type(exc).__name__)
        if active:
            report['stop'] = calls(range(8), 'stop', {'attempt':active}, 45)
        report['cleanup'] = calls(range(8), 'cleanup', budget=45)
    finally:
        save()
        if all(row.get('owned_remaining') == 0 for row in report.get('cleanup', [])):
            (work / 'active.lock').unlink(missing_ok=True)
    summary = {key:report[key] for key in ('revision','run_id','status','expected_cases','cases_passed','cases_failed','cases_pending','npu_test_run','updated_at')}
    summary['batches'] = [{'phase':b['phase'],'qps':b['qps'],'nodes':[row.get('status') for row in b['nodes']]} for b in report['batches']]
    if 'reason' in report:summary['reason']=report['reason']
    print(json.dumps(summary))
    return 0 if report['status'] == 'PASS' else 2


if __name__ == '__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
