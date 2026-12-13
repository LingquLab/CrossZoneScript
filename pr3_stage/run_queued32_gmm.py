"""32p纯GMM缺项排队：连续六次32卡空闲后启动一次原有十项窗口。"""
import argparse
import ast
import concurrent.futures
import hashlib
import json
from pathlib import Path
import sys
import time

from run_queued64_full import BASE_SHA
import run_urma_stage_performance as stage

HOSTS = ['7.248.102.' + str(i) for i in range(65, 69)]
BATCHES = [32, 64, 256, 512, 1024]
PROBE = '''import datetime,json,types
resources=types.ModuleType('resources');exec(compile(RESOURCE,'resource-probe','exec'),resources.__dict__)
helpers=types.ModuleType('helpers');exec(compile(COMMON,'occupancy-probe','exec'),helpers.__dict__)
snapshot=resources.snapshot();occupancy=helpers.occupancy()
print(json.dumps(dict(snapshot=snapshot,secondary_occupancy=occupancy,npu_workloads_started=False,observed_utc=datetime.datetime.now(datetime.timezone.utc).isoformat())),flush=True)
'''


def all_idle(nodes):
    if len(nodes) != len(HOSTS) or [n.get('host') for n in nodes] != HOSTS:
        return False
    for node in nodes:
        snapshot = node.get('snapshot', {})
        cards = snapshot.get('cards', [])
        occupancy = node.get('secondary_occupancy', {})
        if not (node.get('status') == 'queried' and snapshot.get('all_idle') is True
                and snapshot.get('controller_pids') == []
                and snapshot.get('controller_scan_uncertain') is False
                and len(cards) == 8 and {c.get('device') for c in cards} == set(range(8))
                and all(c.get('idle') is True and c.get('query_rc') == 0 and c.get('pids') == [] for c in cards)
                and set(occupancy) == {str(i) for i in range(8)}
                and all(value == 'idle' for value in occupancy.values())):
            return False
    return True


def wait_idle(query, save, seconds, *, now=time.monotonic, pause=time.sleep):
    deadline = now() + seconds
    stable = poll = 0
    while now() < deadline:
        poll += 1
        nodes = query(poll)
        stable = stable + 1 if all_idle(nodes) else 0
        save(dict(stage='WAITING_FOR_IDLE', stable=stable, poll=poll,
                  npu_workloads_started=False, nodes=nodes))
        if now() >= deadline:
            break
        if stable >= 6:
            return
        pause(min(5, max(0, deadline - now())))
    raise RuntimeError('32p idle queue expired before launch; no NPU workload started')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, required=True,
        help='显式JSON：queue_wait_seconds默认14400、允许120～14400；preflight_only默认false，仅CPU验证来源。固定no-dispatch-combine、BS32/64/256/512/1024、T0/T1/C1、phase关闭；空闲后窗口仍执行原逐卡锁和两套占用检查；不重跑Combine失败窗。')
    args = parser.parse_args()
    config = json.loads(args.args_file.read_text(encoding='utf-8'))
    seconds = config.get('queue_wait_seconds', 14400)
    assert type(seconds) is int and 120 <= seconds <= 14400
    output = args.args_file.resolve().parent
    runs = Path.cwd() / 'runs'
    source = (runs / 'pr3-pod2-full-mte-native-A1-20261212/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(source.encode()).hexdigest() == BASE_SHA
    payload = next(ast.literal_eval(n.value) for n in ast.parse(source).body if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == 'PAYLOAD' for t in n.targets))
    compile(PROBE, 'queue32-resource-probe', 'exec')
    plan = dict(op_mode='no-dispatch-combine', batches=BATCHES, hosts=HOSTS,
        queue_wait_seconds=seconds, stable_idle_observations=6, timer_cases=10,
        npu_workloads_started=False, worker_sha256=stage.WORKER_SHA)
    (output / 'queued32-plan.json').write_text(json.dumps(plan, indent=2) + '\n', encoding='utf-8')
    if config.get('preflight_only', False):
        print(json.dumps(dict(status='PASS', purpose='queue32 CPU preflight', plan=plan, host_commands_run=False)), flush=True)
        return
    snapshot = runs / 'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64'
    sys.path.insert(0, str(snapshot))
    from direct_ssh import DirectSSH
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    prelude = 'RESOURCE=' + repr(payload['resource']) + '\nCOMMON=' + repr(payload['common']) + '\n'
    state_path = output / 'queue32-state.json'
    def save(value):
        state_path.write_text(json.dumps(value, indent=2) + '\n', encoding='utf-8')
    with DirectSSH(output / 'queue-resource-logs', HELPER) as ssh:
        def query(poll):
            def node(host):
                return ssh.run(host, remote_script(PROBE, prelude), f'queue-{poll}-{host.rsplit(".", 1)[1]}', timeout=45)
            with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
                return list(pool.map(node, HOSTS))
        wait_idle(query, save, seconds)
    window_args = output / 'window-args.json'
    window_args.write_text(json.dumps(dict(op_mode='no-dispatch-combine', batches=BATCHES,
        launch_deadline_epoch=int(time.time()) + 2700, preflight_only=False,
        collect_saved=False, verify_prelaunch_resources=True)) + '\n', encoding='utf-8')
    save(dict(stage='STARTING_ORIGINAL_WINDOW', plan=plan,
              note='仅队列放行，实际NPU启动和清理以原Host记录为准；不自动重试窗口'))
    original_argv = sys.argv
    try:
        sys.argv = [stage.__file__, '--args-file', str(window_args)]
        stage.main()
    except BaseException:
        save(dict(stage='STOPPED_WITHOUT_PASS', note='原窗口失败，保存首错和资源状态，不自动重试'))
        raise
    finally:
        sys.argv = original_argv
    save(dict(stage='WINDOW_PASS', timer_cases=10))


if __name__ == '__main__':
    main()
