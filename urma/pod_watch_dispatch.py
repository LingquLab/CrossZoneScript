"""在固定八节点空闲窗口运行基础 WRITE 矩阵，保留心跳、逐节点证据和完成记录。"""
import argparse
import concurrent.futures
import contextlib
import json
import os
from pathlib import Path
import re
import time

from pod_transport import PodTransport
import pod_prepare_dispatch
import pod_stage_basic


def main(args):
    run_id = args['run_id']
    assert re.fullmatch('[A-Za-z0-9_.-]{1,64}', run_id)
    work = Path.cwd() / ('dispatch-watch-' + run_id)
    if args.get('action') == 'status':
        report = json.loads((work / 'heartbeat.json').read_text()) if (work / 'heartbeat.json').is_file() else {'status': 'NOT_FOUND'}
        print(json.dumps(report))
        return 0
    if args.get('action') == 'stop':
        saved = json.loads((work / 'summary.json').read_text())
        assert saved['revision'] == args['revision']
        (work / 'stop.requested').touch()
        transport = PodTransport(args, work)
        body = Path(__file__).with_name('remote_dispatch_control.py').read_text()
        def stop(node):
            cfg = dict(node=node, revision=args['revision'], run_id=run_id,
                       action='stop' if saved.get('active_attempt') else 'cleanup')
            if saved.get('active_attempt'):
                cfg['attempt'] = saved['active_attempt']
            return transport.call(node, 'CONFIG=' + repr(cfg) + '\n' + body, 45, 'stop')
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            rows = list(pool.map(stop, range(8)))
        print(json.dumps({'status': 'STOP_REQUESTED', 'nodes': rows}))
        return 0 if all(row.get('owned_remaining') == 0 for row in rows) else 2
    work.mkdir(exist_ok=True)
    assert not (work / 'summary.json').exists(), 'RUN_ID_ALREADY_USED_READ_STATUS_FIRST'
    # 中断后的锁需要先核对旧节点进程与心跳，禁止重放同一个运行标识。
    fd = os.open(work / 'active.lock', os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    os.close(fd)
    transport = PodTransport(args, work)
    body = Path(__file__).with_name('remote_dispatch_control.py').read_text()
    revision = args['revision']
    assert re.fullmatch('[0-9a-f]{40}', revision)
    monitor_seconds = args.get('monitor_seconds', 28800)
    assert 60 <= monitor_seconds <= 86400
    report = dict(run_id=run_id, revision=revision, status='PREPARING', cases_passed=0, cases_failed=0,
                  npu_test_run=False, attempts=[], nodes=[], expected_cases=72)
    passed, failed = set(), set()
    active_attempt = None

    def save():
        report.update(cases_passed=len(passed), cases_failed=len(failed), updated_at=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()))
        (work / 'summary.json').write_text(json.dumps(report, indent=2))
        heartbeat = {key: report[key] for key in ('run_id', 'revision', 'status', 'cases_passed', 'cases_failed', 'expected_cases', 'npu_test_run', 'updated_at')}
        heartbeat['nodes'] = report.get('nodes', [])
        if active_attempt:
            heartbeat['active_attempt'] = active_attempt
        (work / 'heartbeat.json').write_text(json.dumps(heartbeat, indent=2))

    def call(node, action, extra=None, budget=60):
        cfg = dict(revision=revision, run_id=run_id, node=node, action=action)
        cfg.update(extra or {})
        row = transport.call(node, 'CONFIG=' + repr(cfg) + '\n' + body, timeout=budget, label=action)
        if row.get('revision') != revision or row.get('run_id') != run_id:
            row = dict(node=node, host=transport.hosts[node], status='UNKNOWN', reason='IDENTITY_NOT_VERIFIED')
        return row

    def all_call(action, extra=None, budget=60):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            return list(pool.map(lambda node: call(node, action, extra, budget), range(8)))

    def wait_idle(deadline):
        while time.monotonic() < deadline:
            if (work / 'stop.requested').exists():
                report['status'] = 'CANCELLED'
                save()
                return False
            rows = all_call('gate')
            report['nodes'] = [dict(node=r['node'], host=r['host'], devices=r.get('devices', []), all_idle=r.get('all_idle', False)) for r in rows]
            report['status'] = 'WAITING_IDLE'
            save()
            if all(r.get('all_idle', False) for r in rows):
                # 再读一次，避免只凭一张旧占用快照开跑。
                time.sleep(5)
                confirm = all_call('gate')
                if all(r.get('all_idle', False) for r in confirm):
                    return True
            time.sleep(min(60, max(0, deadline - time.monotonic())))
        return False

    try:
        save()
        common = {key: args[key] for key in ('revision', 'host', 'credential_file')}
        with (work / 'prepare.log').open('w') as log, contextlib.redirect_stdout(log):
            code = pod_prepare_dispatch.main(dict(common, container='deepep_test_zzy', sdk_revision=args['sdk_revision']))
        if code:
            raise RuntimeError('CANDIDATE_PREPARE_FAILED')
        with (work / 'stage.log').open('w') as log, contextlib.redirect_stdout(log):
            code = pod_stage_basic.main(common)
        if code:
            raise RuntimeError('CLUSTER_STAGE_FAILED')
        stage = json.loads((Path.cwd() / ('basic-cluster-stage-' + revision[:12]) / 'summary.json').read_text())
        artifacts = stage['nodes'][0]['artifacts']
        preparation = all_call('prepare', dict(artifacts=artifacts), 120)
        report['preparation'] = preparation
        if not all(row.get('status') == 'PASS' for row in preparation):
            raise RuntimeError('RUNTIME_PREPARE_FAILED')
        deadline = time.monotonic() + monitor_seconds
        for group, qps in enumerate(('8:8', '16:8')):
            for attempt_index in range(1, 4):
                if not wait_idle(deadline):
                    if report['status'] != 'CANCELLED':
                        report['status'] = 'WAIT_WINDOW_ENDED'
                    save()
                    break
                active_attempt = 'qp' + qps.replace(':', '_') + '-attempt' + str(attempt_index)
                extra = dict(qps=qps, attempt=active_attempt, seed=transport.hosts[0],
                             skip_cases=sorted(passed | failed), port=28800 + group * 100 + attempt_index * 8,
                             batch_timeout_seconds=300)
                report.update(status='RUNNING', npu_test_run=True, active_attempt=active_attempt)
                save()
                stop_sent = False
                rows = []
                with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                    futures = {pool.submit(call, node, 'run', extra, 360): node for node in range(8)}
                    for future in concurrent.futures.as_completed(futures):
                        row = future.result()
                        rows.append(row)
                        interrupted = row.get('status') == 'BUSY' or row.get('reason') == 'FOREIGN_PROCESS_OR_UNKNOWN_OCCUPANCY'
                        fatal = not row.get('batch_complete', False) and not row.get('passed_cases')
                        if (interrupted or fatal) and not stop_sent:
                            all_call('stop', dict(attempt=active_attempt), 45)
                            stop_sent = True
                rows.sort(key=lambda row: row['node'])
                verified = set.intersection(*(set(row.get('passed_cases', [])) for row in rows))
                passed.update(verified)
                complete = all(row.get('batch_complete', False) for row in rows)
                report['attempts'].append(dict(attempt=active_attempt, nodes=rows))
                cleaned = all_call('cleanup', budget=45)
                report['cleanup'] = cleaned
                if not all(row.get('status') == 'PASS' and row.get('owned_remaining') == 0 for row in cleaned):
                    raise RuntimeError('CLEANUP_NOT_CONFIRMED')
                active_attempt = None
                report.pop('active_attempt', None)
                if (work / 'stop.requested').exists():
                    report['status'] = 'CANCELLED'
                    save()
                    break
                if complete:
                    expected = {tuple(sorted(row['cases'])) for row in rows}
                    if len(expected) != 1:
                        raise RuntimeError('CASE_LISTS_DIFFER')
                    failed.update(set(rows[0]['cases']) - verified)
                    save()
                    break
                collision = any(row.get('status') == 'BUSY' or row.get('reason') == 'FOREIGN_PROCESS_OR_UNKNOWN_OCCUPANCY' for row in rows)
                if not collision:
                    raise RuntimeError('BATCH_FATAL_OR_INCOMPLETE')
                if attempt_index == 3:
                    raise RuntimeError('RESOURCE_COLLISION_LIMIT')
                save()
            if report['status'] in ('WAIT_WINDOW_ENDED', 'CANCELLED'):
                break
        if len(passed | failed) == 72:
            report['status'] = 'PASS' if not failed else 'FAIL'
        elif report['status'] not in ('WAIT_WINDOW_ENDED', 'CANCELLED'):
            report['status'] = 'INCOMPLETE'
    except BaseException as exc:
        report.update(status='FAIL', reason=str(exc)[:100] if isinstance(exc, RuntimeError) else type(exc).__name__)
        if active_attempt:
            report['stop'] = all_call('stop', dict(attempt=active_attempt), 45)
        report['cleanup'] = all_call('cleanup', budget=45)
    finally:
        report['passed_cases'] = sorted(passed)
        report['failed_cases'] = sorted(failed)
        save()
        cleanup_rows = report.get('cleanup', [])
        if not active_attempt or (cleanup_rows and all(row.get('status') == 'PASS' for row in cleanup_rows)):
            (work / 'active.lock').unlink(missing_ok=True)
    # 回传只保留概况，逐卡与逐项证据留在绿区任务目录。
    summary = {key: report[key] for key in ('run_id', 'revision', 'status', 'cases_passed', 'cases_failed', 'expected_cases', 'npu_test_run', 'updated_at')}
    summary['attempts'] = [{'attempt': a['attempt'], 'node_statuses': [n.get('status') for n in a['nodes']]} for a in report['attempts']]
    if 'reason' in report:
        summary['reason'] = report['reason']
    print(json.dumps(summary))
    return 0 if report['status'] == 'PASS' else 2


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
