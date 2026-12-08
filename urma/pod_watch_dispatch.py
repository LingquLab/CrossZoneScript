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

    def write_state(path, value):
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps(value, indent=2))
        temporary.replace(path)

    def save():
        report.update(cases_passed=len(passed), cases_failed=len(failed), passed_cases=sorted(passed), failed_cases=sorted(failed), updated_at=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()))
        write_state(work / 'summary.json', report)
        heartbeat = {key: report[key] for key in ('run_id', 'revision', 'status', 'cases_passed', 'cases_failed', 'expected_cases', 'npu_test_run', 'updated_at')}
        heartbeat.update({k: report[k] for k in ('poll_seconds', 'required_idle_checks', 'consecutive_idle', 'window_seconds', 'cooldown_seconds') if k in report})
        heartbeat['nodes'] = report.get('nodes', [])
        if active_attempt:
            heartbeat['active_attempt'] = active_attempt
        write_state(work / 'heartbeat.json', heartbeat)

    def call(node, action, extra=None, budget=60):
        cfg = dict(revision=revision, run_id=run_id, node=node, action=action, seed=transport.hosts[0])
        cfg.update(extra or {})
        row = transport.call(node, 'CONFIG=' + repr(cfg) + '\n' + body, timeout=budget, label=action)
        if row.get('revision') != revision or row.get('run_id') != run_id:
            row = dict(node=node, host=transport.hosts[node], status='UNKNOWN', reason='IDENTITY_NOT_VERIFIED')
        return row

    def all_call(action, extra=None, budget=60):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            return list(pool.map(lambda node: call(node, action, extra, budget), range(8)))

    def wait_idle(deadline):
        consecutive = 0
        while time.monotonic() < deadline:
            if (work / 'stop.requested').exists():
                report['status'] = 'CANCELLED'
                save()
                return False
            started = time.monotonic()
            rows = all_call('gate', budget=30)
            report['nodes'] = [dict(node=r['node'], host=r['host'], devices=r.get('devices', []), all_idle=r.get('all_idle', False)) for r in rows]
            consecutive = consecutive + 1 if all(r.get('all_idle', False) for r in rows) else 0
            report.update(status='WAITING_IDLE', consecutive_idle=consecutive)
            save()
            if consecutive >= 2:
                return True
            time.sleep(max(0, min(5 - (time.monotonic() - started), deadline - time.monotonic())))
        return False

    try:
        save()
        common = {key: args[key] for key in ('revision', 'host', 'credential_file')}
        if not args.get('reuse_staged', False):
            with (work / 'prepare.log').open('w') as log, contextlib.redirect_stdout(log):
                code = pod_prepare_dispatch.main(dict(common, container='deepep_test_zzy', sdk_revision=args['sdk_revision']))
            if code:
                raise RuntimeError('CANDIDATE_PREPARE_FAILED')
            with (work / 'stage.log').open('w') as log, contextlib.redirect_stdout(log):
                code = pod_stage_basic.main(common)
            if code:
                raise RuntimeError('CLUSTER_STAGE_FAILED')
        stage = json.loads((Path.cwd() / ('basic-cluster-stage-' + revision[:12]) / 'summary.json').read_text())
        assert stage['status'] == 'PASS' and stage['revision'] == revision
        artifacts = stage['nodes'][0]['artifacts']
        preparation = all_call('prepare', dict(artifacts=artifacts), 120)
        report['preparation'] = preparation
        if not all(row.get('status') == 'PASS' for row in preparation):
            raise RuntimeError('RUNTIME_PREPARE_FAILED')
        planned = call(0, 'plan')
        if planned.get('status') != 'PASS':
            raise RuntimeError('PLAN_QUERY_FAILED')
        groups = planned['groups']
        expected = set().union(*(set(names) for names in groups.values()))
        assert len(expected) == 72 and sum(map(len, groups.values())) == 72
        resume = args.get('resume_run_id')
        if resume:
            assert re.fullmatch('[A-Za-z0-9_.-]{1,64}', resume) and resume != run_id
            previous = json.loads((Path.cwd() / ('dispatch-watch-' + resume) / 'summary.json').read_text())
            assert not (Path.cwd() / ('dispatch-watch-' + resume) / 'active.lock').exists()
            assert previous['revision'] == revision
            assert len(previous.get('cleanup', [])) == 8
            assert all(row.get('owned_remaining') == 0 for row in previous['cleanup'])
            passed.update(previous.get('passed_cases', []))
            failed.update(previous.get('failed_cases', []))
            assert not passed & failed and passed | failed <= expected
        deadline = time.monotonic() + monitor_seconds
        runtime_budget = args.get('window_seconds', 180)
        assert 60 <= runtime_budget <= 210
        report.update(poll_seconds=5, required_idle_checks=2, window_seconds=runtime_budget,
                      cooldown_seconds=60, metrics={})
        no_progress = 0
        while expected - passed - failed:
            if not wait_idle(deadline):
                if report['status'] != 'CANCELLED':
                    report['status'] = 'WAIT_WINDOW_ENDED'
                break
            qps = next(q for q, names in groups.items() if set(names) - passed - failed)
            index = len(report['attempts']) + 1
            active_attempt = 'qp' + qps.replace(':', '_') + '-window' + str(index)
            extra = dict(qps=qps, attempt=active_attempt, seed=transport.hosts[0],
                         skip_cases=sorted(passed | failed), port=28800 + (index % 100) * 8,
                         batch_timeout_seconds=runtime_budget)
            report.update(status='LAUNCHING', active_attempt=active_attempt)
            save()
            stop_sent = False
            rows = []
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                futures = [pool.submit(call, node, 'run', extra, runtime_budget + 75) for node in range(8)]
                for future in concurrent.futures.as_completed(futures):
                    row = future.result()
                    rows.append(row)
                    report['npu_test_run'] |= row.get('npu_test_run', False)
                    interrupted = row.get('status') in ('BUSY', 'UNKNOWN') or row.get('reason') == 'FOREIGN_PROCESS_OR_UNKNOWN_OCCUPANCY'
                    fatal = not row.get('batch_complete', False) and row.get('reason') not in ('WINDOW_ENDED', 'CLUSTER_STOP_REQUESTED')
                    if (interrupted or fatal) and not stop_sent:
                        all_call('stop', dict(attempt=active_attempt), 45)
                        stop_sent = True
            rows.sort(key=lambda row: row['node'])
            verified = set.intersection(*(set(row.get('passed_cases', [])) for row in rows))
            validation_failed = set().union(*(set(row.get('failed_cases', [])) for row in rows))
            assert verified | validation_failed <= expected
            before = len(passed | failed)
            failed.update(validation_failed)
            passed.update(verified - failed)
            passed.difference_update(failed)
            report['metrics'].update({name: metrics for row in rows for name, metrics in row.get('metrics', {}).items() if name in passed})
            report['attempts'].append(dict(attempt=active_attempt, nodes=rows))
            cleaned = all_call('cleanup', budget=45)
            report['cleanup'] = cleaned
            if not all(row.get('status') == 'PASS' and row.get('owned_remaining') == 0 for row in cleaned):
                raise RuntimeError('CLEANUP_NOT_CONFIRMED')
            active_attempt = None
            report.pop('active_attempt', None)
            report['passed_cases'] = sorted(passed)
            report['failed_cases'] = sorted(failed)
            save()
            if (work / 'stop.requested').exists():
                report['status'] = 'CANCELLED'
                break
            collision = any(row.get('status') == 'BUSY' or row.get('reason') == 'FOREIGN_PROCESS_OR_UNKNOWN_OCCUPANCY' for row in rows)
            unknown = any(row.get('status') == 'UNKNOWN' for row in rows)
            unexpected_exit = any(not row.get('batch_complete', False) and row.get('status') != 'BUSY'
                                  and row.get('reason') not in ('WINDOW_ENDED', 'CLUSTER_STOP_REQUESTED', 'FOREIGN_PROCESS_OR_UNKNOWN_OCCUPANCY') for row in rows)
            if unknown or unexpected_exit:
                raise RuntimeError('BATCH_FATAL_OR_INCOMPLETE')
            no_progress = no_progress + 1 if len(passed | failed) == before and not collision else 0
            if no_progress >= 2:
                raise RuntimeError('NO_PROGRESS_IN_TWO_WINDOWS')
            if expected - passed - failed and time.monotonic() < deadline:
                report['status'] = 'COOLDOWN'
                save()
                # 每个窗口后至少释放一分钟；之后重新累计两次空闲，不连续占用。
                cooldown_end = time.monotonic() + 60
                while time.monotonic() < cooldown_end and not (work / 'stop.requested').exists():
                    time.sleep(min(5, cooldown_end - time.monotonic()))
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
