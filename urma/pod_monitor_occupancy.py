"""独立监控已授权的八节点占用；准备或构建失败不会停止本监控，不启动任何 NPU 用例。"""
import argparse
import concurrent.futures
import json
from pathlib import Path
import re
import time
from pod_transport import PodTransport


def main(args):
    run_id = args['run_id']
    assert re.fullmatch('[A-Za-z0-9_.-]{1,64}', run_id)
    work = Path.cwd() / ('pod-occupancy-' + run_id)
    if args.get('action') == 'status':
        p = work / 'heartbeat.json'
        print(p.read_text() if p.is_file() else json.dumps({'status': 'NOT_FOUND'}))
        return 0
    work.mkdir(exist_ok=True)
    assert not (work / 'heartbeat.json').exists(), 'RUN_ID_ALREADY_USED_READ_STATUS_FIRST'
    seconds = args.get('monitor_seconds', 28800)
    assert 60 <= seconds <= 86400
    poll_seconds = args.get('poll_seconds', 5)
    assert 5 <= poll_seconds <= 60
    transport = PodTransport(args, work)
    body = Path(__file__).with_name('remote_audit_dispatch.py').read_text()
    source = 'CONFIG=' + repr(dict(revisions=args['revisions'])) + '\n' + body
    deadline = time.monotonic() + seconds
    next_poll = time.monotonic()
    snapshots = 0
    report = dict(run_id=run_id, status='MONITORING', npu_test_run=False, snapshots=0,
                  poll_seconds=poll_seconds, consecutive_idle=0)
    while time.monotonic() < deadline:
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            rows = list(pool.map(lambda node: transport.call(node, source, 60, 'occupancy'), range(8)))
        snapshots += 1
        idle = sum(d['state'] == 'idle' for row in rows for d in row.get('devices', []))
        busy = sum(d['state'] == 'busy' for row in rows for d in row.get('devices', []))
        report.update(snapshots=snapshots, updated_at=time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                      idle_cards=idle, busy_cards=busy, unknown_cards=64-idle-busy,
                      connected_nodes=sum(row.get('status') == 'OBSERVED' for row in rows),
                      all_64_idle=idle == 64, nodes=rows)
        report['consecutive_idle'] = report['consecutive_idle'] + 1 if idle == 64 else 0
        (work / 'heartbeat.json').write_text(json.dumps(report, indent=2))
        with (work / 'history.jsonl').open('a') as history:
            history.write(json.dumps({key: report[key] for key in ('updated_at','idle_cards','busy_cards','unknown_cards','connected_nodes')})+'\n')
        next_poll = max(next_poll + poll_seconds, time.monotonic())
        time.sleep(max(0, min(next_poll, deadline)-time.monotonic()))
    report['status'] = 'MONITOR_WINDOW_ENDED'
    (work / 'heartbeat.json').write_text(json.dumps(report, indent=2))
    print(json.dumps({key: value for key, value in report.items() if key != 'nodes'}))
    return 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
