"""从 65–68 选择两台空闲节点，固定节点配对后执行 EP16 对照。"""
import concurrent.futures as cf
import datetime
import fcntl
import itertools
import json
import os
from pathlib import Path
import shlex
import time

import controller
from node_tilexr1216_ep16 import PINS, RECIPE, ROOT

REPORT = ROOT / 'tilexr1216-ep16/reports/run01'
NODE_SCRIPT = 'node_tilexr1216_ep16.py'


def configurations():
    result = []
    order = [('original', 'correctness', 0), ('sentinel', 'correctness', 0),
             ('original', 'profile', 0), ('sentinel', 'profile', 0)]
    for repeat in range(1, 4):
        order += [(variant, 'perf', repeat) for variant in
                  (('original', 'sentinel') if repeat % 2 else ('sentinel', 'original'))]
    for index, (variant, phase, repeat) in enumerate(order, 1):
        prefix = 'pr3' if variant == 'original' else 'sentinel'
        result.append(dict(case=f'{prefix}-16p-bs256-tilexr1216-r{repeat}-{phase}-mte',
            variant=variant, phase=phase, repeat=repeat, bs=256, backend='mte',
            port=63400 + index, domain=2400 + index))
    return result


def wait_pair(selected, timeout=120):
    deadline = time.monotonic() + timeout
    stable_pair, since = None, None
    while True:
        rows, _ = controller.idle()
        idle = sorted(row['node'] for row in rows
                      if row['exit_code'] == 0 and set(row.get('occupancy', {}).values()) == {'idle'})
        pair = selected if selected and set(selected) <= set(idle) else None
        if selected is None:
            available = list(itertools.combinations(idle, 2))
            if stable_pair in available:
                pair = stable_pair
            elif available:
                pair = available[0]
        now = time.monotonic()
        if pair is None or pair != stable_pair:
            since = now if pair is not None else None
        stable_pair = pair
        ready = since is not None and now - since >= 15
        (REPORT / 'idle.json').write_text(json.dumps(dict(
            checked_at=datetime.datetime.now(datetime.timezone.utc).isoformat(), nodes=rows,
            candidate_nodes=pair, ready=ready, stable_seconds=0 if since is None else round(now-since)), indent=2))
        if ready or now >= deadline:
            return list(pair) if ready else None, rows
        time.sleep(min(5, max(0, deadline-now)))


def execute():
    # 独立报告目录上的锁防止重复启动同一批次。
    lock = (REPORT / 'controller.lock').open('a')
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print(json.dumps(dict(stage='EP16_COORDINATOR_ALREADY_RUNNING')), flush=True)
        return 3
    state = REPORT / 'controller-state.json'
    state.write_text(json.dumps(dict(pid=os.getpid(), started=datetime.datetime.now(datetime.timezone.utc).isoformat(), status='RUNNING')))
    code = 1
    try:
        code = run_cases()
        return code
    finally:
        state.write_text(json.dumps(dict(pid=os.getpid(), status='EXITED', exit_code=code,
            finished=datetime.datetime.now(datetime.timezone.utc).isoformat())))
        fcntl.flock(lock, fcntl.LOCK_UN)
        lock.close()


def run_cases():
    cases = configurations()
    identity = dict(revisions=PINS, world_size=16, cases=cases)
    start = REPORT / 'start.json'
    if start.exists():
        assert json.loads(start.read_text()) == identity
    else:
        start.write_text(json.dumps(identity, indent=2))
    selection = REPORT / 'nodes.json'
    selected = json.loads(selection.read_text()) if selection.exists() else None
    progress = REPORT / 'progress.json'
    completed = json.loads(progress.read_text()) if progress.exists() else []
    assert len({row['case'] for row in completed}) == len(completed)
    assert not completed or selected is not None
    deadline = time.monotonic() + 2700
    for config in cases:
        cached = next((row for row in completed if row['case'] == config['case']), None)
        if not cached:
            receipt = REPORT / (config['case'] + '-results.json')
            if receipt.exists():
                nodes = json.loads(receipt.read_text())
                print(json.dumps(dict(stage='EP16_CASE_FAILED', case=config['case'], nodes=nodes,
                    completed_runs=len(completed), preserved_failure=True)), flush=True)
                return 1
            if deadline - time.monotonic() < 750:
                print(json.dumps(dict(stage='EP16_BATCH_LIMIT', completed_runs=len(completed), nodes=selected)), flush=True)
                return 3
            for attempt in range(5):
                pair, states = wait_pair(selected)
                if pair or deadline - time.monotonic() < 750:
                    break
            if pair is None:
                print(json.dumps(dict(stage='EP16_WAITING_FOR_IDLE', next_case=config['case'],
                                      selected_nodes=selected, nodes=states, completed_runs=len(completed))), flush=True)
                return 3
            if selected is None:
                selected = pair
                selection.write_text(json.dumps(selected))
                print(json.dumps(dict(stage='EP16_NODES_SELECTED', nodes=selected,
                                      master='7.248.102.'+str(selected[0]))), flush=True)
        def one(node):
            params = dict(config, rank=selected.index(node), nodes=selected, master='7.248.102.'+str(selected[0]))
            option = '--verify-json' if cached else '--config-json'
            command = 'python3 ' + str(RECIPE / NODE_SCRIPT) + ' ' + option + ' ' + shlex.quote(json.dumps(params))
            code, out, err = controller.remote(node, command)
            (REPORT / (config['case'] + f'-node{node}.log')).write_text(out + '\n' + err)
            rows = [json.loads(line) for line in out.splitlines() if line.startswith('{')]
            assert len(rows) == 1, 'EP16_INVALID_NODE_RECEIPT'
            return dict(node=node, process_exit=code, **rows[0])
        with cf.ThreadPoolExecutor(max_workers=2) as pool:
            nodes = list(pool.map(one, selected))
        (REPORT / (config['case'] + '-results.json')).write_text(json.dumps(nodes, indent=2))
        if not all(row.get('status') == 'PASS' and row['process_exit'] == row['exit_code'] == 0 for row in nodes):
            print(json.dumps(dict(stage='EP16_CASE_FAILED', case=config['case'], nodes=nodes,
                                  completed_runs=len(completed))), flush=True)
            return 1
        assert all(row['revision'] == PINS[config['variant']] and row['variant'] == config['variant'] for row in nodes)
        if cached:
            print(json.dumps(dict(cached, reused=True)), flush=True)
            continue
        summary = dict(config, nodes=selected, ranks=sum(row['ranks'] for row in nodes),
            traces=sum(row['phase_traces'] for row in nodes), revision=PINS[config['variant']],
            output_checked=all(row['output_checked'] for row in nodes))
        assert summary['ranks'] == 16
        completed.append(summary)
        temporary = progress.with_suffix('.part')
        temporary.write_text(json.dumps(completed, indent=2)); temporary.replace(progress)
        print(json.dumps(summary), flush=True)
    (REPORT / 'complete.json').write_text(json.dumps(completed, indent=2))
    print(json.dumps(dict(stage='EP16_TESTS_COMPLETE', nodes=selected, cases=len(cases), revisions=PINS)), flush=True)
    return 0


if __name__ == '__main__':
    REPORT.mkdir(parents=True, exist_ok=True)
    try:
        raise SystemExit(execute())
    except Exception as error:
        print(json.dumps(dict(stage='EP16_CONTROLLER_ERROR', error=type(error).__name__, detail=str(error)[:350])), flush=True)
        raise SystemExit(1)
