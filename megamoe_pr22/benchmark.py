"""单批 EP64 测试：先占用检查与互斥锁，保留回执并执行有界收尾。"""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import re
import shlex

from common import CONTAINER, HOSTS, REVISION, ROOT, connect, folder, options, remote
from configure_transport import execute as inspect_transport


def main():
    args = options()
    assert set(args) == {'timer', 'tokens', 'label', 'timeout'}
    assert type(args['timer']) is int and args['timer'] in (0, 1)
    assert args['tokens'] and all(type(n) is int and n in (32, 64, 128, 256, 512, 1024) for n in args['tokens'])
    assert re.fullmatch(r'[a-zA-Z0-9_-]{1,40}', args['label'])
    assert type(args['timeout']) is int and 300 <= args['timeout'] <= 1800
    saved = folder('benchmark-' + args['label'])
    report = dict(status='failed', phase='ep64_benchmark', revision=REVISION, parameters=args,
                  npu_workloads_started=False, saved_report=str(saved / 'result.json'))
    locks = []
    def checkpoint():
        (saved / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')

    checker = Path(__file__).with_name('check_npu_status.py').read_text(encoding='utf-8')
    occupancy = r'''import json,subprocess,sys
config=dict(version=1,defaults=dict(devices=list(range(8)),probe_timeout_seconds=12),environments=[dict(name=HOST,ssh='local')])
p=subprocess.run([sys.executable,'-B','-c',CHECKER,'-'],input=json.dumps(config).encode(),capture_output=True,timeout=35)
result=dict(host=HOST,exit_code=p.returncode,safe_to_use=False)
try:
    data=json.loads(p.stdout)
    result['safe_to_use']=p.returncode==0 and data.get('safe_to_use') is True
    result['devices']=[dict(id=d['id'],state=d['state']) for e in data['environments'] for d in e['devices']]
except Exception: result['error']='occupancy_unrecognized'
print(json.dumps(result))
'''
    def inspect_occupancy():
        def one(host):
            source = 'HOST=' + repr(host) + '\nCHECKER=' + repr(checker) + '\n' + occupancy
            return remote(host, source, saved, 45)
        with ThreadPoolExecutor(max_workers=8) as pool:
            return list(pool.map(one, HOSTS))

    try:
        report['stage'] = 'ensure_existing_containers_running'
        ensure_code = r'''import json,subprocess
from pathlib import Path
p=subprocess.run(['docker','inspect',CONTAINER],capture_output=True,timeout=15)
assert p.returncode==0,'container_inspect_failed'
x=json.loads(p.stdout)[0]
result=dict(host=HOST,status='failed',container_id=x['Id'][:12],before_state={k:x['State'].get(k) for k in ('Status','Running','ExitCode','OOMKilled')},started=False,memory_limit_bytes=x['HostConfig'].get('Memory'))
try:
    if not x['State']['Running']:
        assert x['Config'].get('Entrypoint')==['/bin/bash'] and x['Config'].get('Cmd')==['-c','exec sleep infinity'],'container_startup_changed'
        p=subprocess.run(['docker','start',CONTAINER],capture_output=True,timeout=25)
        assert p.returncode==0,'container_start_failed'
        result['started']=True
    x=json.loads(subprocess.check_output(['docker','inspect',CONTAINER],timeout=15))[0]
    assert x['State']['Running'],'container_not_running_after_start'
    result.update(status='passed',running=True)
except Exception as exc:
    result['error_type']=type(exc).__name__
    result['reason']=str(exc)[:160] if isinstance(exc,AssertionError) else 'container_start_failed'
print(json.dumps(result))
'''
        def ensure(host):
            source = 'HOST=' + repr(host) + '\nCONTAINER=' + repr(CONTAINER) + '\n' + ensure_code
            return remote(host, source, saved, 65)
        with ThreadPoolExecutor(max_workers=8) as pool:
            report['containers'] = list(pool.map(ensure, HOSTS))
        checkpoint()
        assert all(row.get('status') == 'passed' for row in report['containers']), 'containers_not_ready'
        report['stage'] = 'transport_preflight'
        report['transport'] = inspect_transport(probe_only=True)
        checkpoint()
        assert report['transport'].get('status') == 'passed', 'worker_transport_not_ready'
        report['stage'] = 'acquire_device_locks'
        lock_code = ('import fcntl,sys\nfrom pathlib import Path\nlocks=[]\n'
            + 'root=Path(' + repr(ROOT) + ') / ".git"\n'
            + 'for device in range(8):\n f=(root/("npu-device-"+str(device)+".lock")).open("a")\n fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)\n locks.append(f)\n'
            + 'print("PR22_LOCKED",flush=True)\nsys.stdin.read(1)\n')
        for host in HOSTS:
            client = connect(host)
            try:
                stdin, stdout, stderr = client.exec_command('timeout ' + str(args['timeout'] + 240) + 's python3 -B -c ' + shlex.quote(lock_code), timeout=15)
                assert stdout.readline().strip() == 'PR22_LOCKED', 'device_lock_unavailable_' + host
                locks.append((client, stdin, stdout, stderr))
            except BaseException:
                client.close()
                raise
        report['stage'] = 'occupancy_preflight'
        report['before'] = inspect_occupancy()
        checkpoint()
        assert all(row.get('safe_to_use') is True for row in report['before']), 'target_devices_not_idle'
        report['stage'] = 'run_original_entry'
        code = Path(__file__).with_name('benchmark_remote.py').read_text(encoding='utf-8')
        constants = dict(ROOT=ROOT, HOSTS=HOSTS, CONTAINER=CONTAINER, REVISION=REVISION, CONFIG=args)
        source = '\n'.join(k + '=' + repr(v) for k, v in constants.items()) + '\n' + code
        report['npu_workloads_started'] = True
        checkpoint()
        report['run'] = remote(HOSTS[0], source, saved, args['timeout'] + 100)
        report['stage'] = 'occupancy_postcheck'
        report['after'] = inspect_occupancy()
        checkpoint()
        assert report['run'].get('status') == 'passed', 'benchmark_failed_read_saved_logs'
        assert all(row.get('safe_to_use') is True for row in report['after']), 'device_cleanup_not_confirmed'
        report.update(status='passed', stage='completed', all_64_devices_idle_after=True)
    except Exception as exc:
        report['error_type'] = type(exc).__name__
        report['reason'] = str(exc)[:180] if isinstance(exc, AssertionError) else 'read_saved_benchmark_report'
    finally:
        for client, stdin, stdout, stderr in reversed(locks):
            try:
                stdin.write('x')
                stdin.flush()
                stdin.channel.shutdown_write()
                stdout.channel.recv_exit_status()
            except Exception:
                pass
            finally:
                client.close()
        report['device_lock_connections_closed'] = True
        checkpoint()
    print(json.dumps(report))
    if report['status'] != 'passed':
        raise SystemExit(1)


if __name__ == '__main__':
    main()
