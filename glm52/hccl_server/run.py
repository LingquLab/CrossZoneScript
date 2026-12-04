"""Run the installed HCCL benchmark from the server; report its native table."""
import argparse
import concurrent.futures
import csv
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys
import time
import uuid

APP = Path('/root/hccl_alltoall')
RESULTS = APP / 'results'
HOSTS = ('141.62.19.18', '141.62.19.63')
PYTHON = '/home/x00503911/miniconda3/bin/python3'
CANN = Path('/usr/local/Ascend/cann-9.2.0')
BINARY = CANN / 'tools/hccl_test/bin/alltoall_test'
BINARY_SHA = '1b5011cb4c160af0ac89904686e15664ee20617f029491be1d6141996b80c665'
INPUT_BYTES = 536870912


def run_path(run_id):
    if not re.fullmatch(r'hccl-\d{8}T\d{6}-[0-9a-f]{8}', run_id or ''):
        raise ValueError('Invalid run ID')
    return RESULTS / run_id


def save(path, data):
    path.write_text(json.dumps(data, indent=2), encoding='utf-8')


def native_command(iterations, warmup, accelerator='aicpu_ts'):
    return [str(BINARY), '-b', str(INPUT_BYTES), '-e', str(INPUT_BYTES),
            '-d', 'int32', '-p', '8', '-w', str(warmup), '-n', str(iterations),
            '-c', '1', '-t', '0', '-a', accelerator]


def parse_native(text):
    headers = [line for line in text.splitlines() if 'aveg_time(us)' in line]
    rows = [line for line in text.splitlines()
            if re.match(r'^\s*' + str(INPUT_BYTES) + r'\s*\|', line)]
    if len(rows) != 1 or not headers:
        raise ValueError('Expected one HCCL result row with aveg_time(us) header')
    fields = [value.strip() for value in rows[0].split('|') if value.strip()]
    if len(fields) != 4 or fields[3].lower() != 'success':
        raise ValueError('HCCL did not print check_result=success')
    latency, bandwidth = float(fields[1]), float(fields[2])
    if not all(math.isfinite(value) and value > 0 for value in (latency, bandwidth)):
        raise ValueError('Invalid native HCCL timing or bandwidth')
    return {'data_size_bytes': int(fields[0]), 'aveg_time_us': latency,
            'aveg_time_ms': latency / 1000.0, 'alg_bandwidth_GBps': bandwidth,
            'check_result': fields[3], 'native_header': headers[-1],
            'native_result_row': rows[0], 'statistics_source': 'HCCL native stdout table'}


def addresses():
    data = json.loads(subprocess.check_output(['/usr/sbin/ip', '-j', 'addr', 'show'], timeout=8))
    return {address['local']: item['ifname'] for item in data
            for address in item.get('addr_info', []) if 'local' in address}


def inventory():
    def one(device):
        try:
            process = subprocess.run(['/usr/local/sbin/npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)],
                                     capture_output=True, text=True, timeout=12)
        except subprocess.TimeoutExpired:
            return {'device': device, 'pids': [], 'available': False, 'probe_error': 'TimeoutExpired'}
        pids = sorted(set(int(value) for value in re.findall(r'Process id\s*:\s*(\d+)', process.stdout)))
        recognized = bool(re.search(r'NPU ID\s*:\s*' + str(device) + r'(?:\s|$)', process.stdout))
        return {'device': device, 'pids': pids,
                'available': process.returncode == 0 and recognized and not pids}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        devices = list(pool.map(one, range(8)))
    return {'devices': devices, 'available': all(item['available'] for item in devices)}


def owned(run):
    marker = ('BENCHMARK_HCCL_RUN=' + str(run)).encode()
    found = []
    for path in Path('/proc').glob('[0-9]*'):
        try:
            if path.stat().st_uid != os.getuid():
                continue
            executable = (path / 'exe').resolve()
            command = (path / 'cmdline').read_bytes().split(b'\0')
            rank_wrapper = (str(APP / 'run.py').encode() in command and b'--rank' in command
                            and run.name.encode() in command)
            marked = marker in (path / 'environ').read_bytes().split(b'\0')
            if not (rank_wrapper or executable == BINARY.resolve() and marked):
                continue
            fields = (path / 'stat').read_text().rsplit(')', 1)[1].split()
            if fields[0] != 'Z':
                found.append({'pid': int(path.name), 'start_ticks': fields[19]})
        except (OSError, ValueError):
            pass
    return found


def cleanup(run):
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for item in owned(run):
            try:
                path = Path('/proc', str(item['pid']), 'stat')
                if path.read_text().rsplit(')', 1)[1].split()[19] == item['start_ticks']:
                    os.kill(item['pid'], sig)
            except (OSError, ValueError):
                pass
        end = time.monotonic() + 3
        while owned(run) and time.monotonic() < end:
            time.sleep(0.1)
    return {'remaining_task_processes': owned(run)}


def host_action(args):
    if args.host_action == 'inspect':
        linked = subprocess.run(['ldd', str(BINARY)], env=environment(), capture_output=True, text=True, timeout=15)
        return {'binary': str(BINARY), 'binary_sha256': hashlib.sha256(BINARY.read_bytes()).hexdigest(),
                'python_present': Path(PYTHON).is_file(), 'environment_present': (CANN / 'set_env.sh').is_file(),
                'mpirun_present': Path('/usr/local/mpich-4.1.3/bin/mpirun').is_file(),
                'libraries_ok': linked.returncode == 0 and 'not found' not in linked.stdout,
                'system_rootinfo_sha256': hashlib.sha256(Path('/etc/hccl_rootinfo.json').read_bytes()).hexdigest()}
    if args.host_action == 'resources':
        return inventory()
    run = run_path(args.run_id)
    if args.host_action == 'prepare':
        run.mkdir(mode=0o700, parents=True, exist_ok=False)
        save(run / 'config.json', {'iterations': args.iterations, 'warmup': args.warmup, 'accelerator': args.accelerator, 'buffer_mib': args.buffer_mib, 'topology': args.topology})
        return {'status': 'PREPARED'}
    if args.host_action == 'ready':
        return {'ready': len(list(run.glob('rank-*.ready.json'))),
                'blocked': [json.loads(path.read_text()) for path in run.glob('rank-*.blocked.json')]}
    if args.host_action == 'go':
        (run / 'GO').write_text('GO\n')
        return {'status': 'GO'}
    if args.host_action == 'cleanup':
        return cleanup(run)
    raise ValueError('Unknown host action')


def call_host(host, action, args, timeout=35):
    command = [PYTHON, str(APP / 'run.py'), '--host-action', action,
               '--iterations', str(args.iterations), '--warmup', str(args.warmup),
               '--accelerator', args.accelerator, '--buffer-mib', str(args.buffer_mib), '--topology', args.topology]
    if args.run_id:
        command += ['--run-id', args.run_id]
    if host != HOSTS[0]:
        command = ['ssh', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes',
                   '-o', 'ConnectTimeout=8', 'root@' + host, shlex.join(command)]
    process = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    if process.returncode:
        raise RuntimeError('Host action failed: ' + host + ' ' + action + ': ' + process.stderr[-400:])
    return json.loads(process.stdout)


def parallel(action, args):
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        values = list(pool.map(lambda host: call_host(host, action, args), HOSTS))
    return [{'host': host, **value} for host, value in zip(HOSTS, values)]


def rank_main(args):
    run = run_path(args.run_id)
    os.environ['BENCHMARK_HCCL_RUN'] = str(run)
    rank = int(next(os.environ[key] for key in ('PMI_RANK', 'PMIX_RANK', 'OMPI_COMM_WORLD_RANK') if key in os.environ))
    if not 0 <= rank < 16:
        raise ValueError('Unexpected MPI rank')
    device = rank % 8
    config = json.loads((run / 'config.json').read_text())
    if hashlib.sha256(BINARY.read_bytes()).hexdigest() != BINARY_SHA:
        raise RuntimeError('Installed HCCL binary differs from the validated version')
    process = subprocess.run(['/usr/local/sbin/npu-smi', 'info', '-t', 'proc-mem', '-i', str(device)],
                             capture_output=True, text=True, timeout=12)
    busy = bool(re.search(r'Process id\s*:\s*\d+', process.stdout))
    recognized = bool(re.search(r'NPU ID\s*:\s*' + str(device) + r'(?:\s|$)', process.stdout))
    if process.returncode or busy or not recognized:
        save(run / ('rank-' + str(rank) + '.blocked.json'), {'rank': rank, 'device': device})
        return 75
    local = addresses();host = HOSTS[rank // 8]
    interface = local[host]
    log_dir = run / ('plog-rank-' + str(rank));log_dir.mkdir(mode=0o700)
    command = native_command(config['iterations'], config['warmup'], config['accelerator'])
    save(run / ('rank-' + str(rank) + '.ready.json'), {'rank': rank, 'pid': os.getpid(), 'command': command, 'accelerator': config['accelerator'], 'buffer_mib': config['buffer_mib'], 'topology': config['topology']})
    deadline = time.monotonic() + 45
    while not (run / 'GO').is_file():
        if time.monotonic() >= deadline:
            return 75
        time.sleep(0.05)
    env = dict(os.environ)
    env.update(HCCL_IF_IP=host, HCCL_SOCKET_IFNAME=interface, HCCL_CONNECT_TIMEOUT='180',
               HCCL_EXEC_TIMEOUT='300', ASCEND_PROCESS_LOG_PATH=str(log_dir))
    if config['buffer_mib']:
        env['HCCL_BUFFSIZE'] = str(config['buffer_mib'])
    for suffix, fd in (('stdout', 1), ('stderr', 2)):
        stream = os.open(run / ('rank-' + str(rank) + '.' + suffix), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        os.dup2(stream, fd);os.close(stream)
    if config['topology'] == 'ub-clos':
        selected = Path('/etc/hccl_rootinfo-01.json')
        approved = ('1f9d4a69da944e733a43f30d55f2cc440d5a0028bfa596661eadc02c84f5a50b',
                    '82a5b10d4649cff0344ec4d254d69d6c7488c5ce74b333dff872e7db0feee8fb')[rank // 8]
        if hashlib.sha256(selected.read_bytes()).hexdigest() != approved:
            raise RuntimeError('UB Clos topology changed; verify before using it')
        namespace = shutil.which('unshare');mount = shutil.which('mount')
        if not namespace or not mount:raise RuntimeError('Private mount namespace tools unavailable')
        # The namespace is made private before the bind; the host mount table
        # and every unrelated process continue to see their original file.
        script = 'set -e\n"$1" --bind /etc/hccl_rootinfo-01.json /etc/hccl_rootinfo.json\nshift\nexec "$@"'
        invocation = [namespace, '--mount', '--propagation', 'private',
                      '/bin/bash', '--noprofile', '--norc', '-c', script,
                      'hccl-private-topology', mount, *command]
        os.execve(namespace, invocation, env)
    os.execve(str(BINARY), command, env)


def environment():
    setup = 'source /usr/local/Ascend/cann-9.2.0/set_env.sh >/dev/null 2>&1\nexec /usr/bin/env -0'
    captured = subprocess.check_output(['/bin/bash', '--noprofile', '--norc', '-c', setup], timeout=15)
    env = {key: value for key, value in os.environ.items() if not key.startswith(('TILEXR_', 'HCCL_'))}
    for item in captured.split(b'\0'):
        if b'=' in item:
            key, value = item.decode().split('=', 1)
            if key in ('PATH', 'LD_LIBRARY_PATH', 'PYTHONPATH') or key.startswith(('ASCEND_', 'CANN_', 'TOOLCHAIN_')):
                env[key] = value
    env['LD_LIBRARY_PATH'] = '/usr/local/mpich-4.1.3/lib:/usr/local/Ascend/driver/lib64/driver:' + env.get('LD_LIBRARY_PATH', '')
    return env


class PrelaunchBusy(Exception):
    pass


def one_test(args):
    args.run_id = 'hccl-' + time.strftime('%Y%m%dT%H%M%S', time.gmtime()) + '-' + uuid.uuid4().hex[:8]
    parallel('prepare', args)
    run = run_path(args.run_id)
    command = ['/usr/local/mpich-4.1.3/bin/mpirun', '-n', '16', '-ppn', '8',
               '-hosts', ','.join(HOSTS), '-wdir', str(run), PYTHON,
               str(APP / 'run.py'), '--rank', '--run-id', args.run_id]
    env = environment();env['BENCHMARK_HCCL_RUN'] = str(run)
    record = {'status': 'RUNNING', 'run_id': args.run_id, 'command': command,
              'native_command': native_command(args.iterations, args.warmup, args.accelerator),
              'iterations': args.iterations, 'warmup': args.warmup,
              'accelerator': args.accelerator, 'buffer_mib': args.buffer_mib,
              'topology': args.topology,
              'timing_mode': 'native HCCL -t 0; host submission gaps may be included',
              'host_submission_excluded': False,
              'timeout_seconds': args.timeout, 'kernel_launch_requested': False}
    process = None;start_ticks = None;started = time.monotonic();busy = False
    def interrupted(signum, frame):
        raise InterruptedError('Interrupted by signal ' + str(signum))
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, interrupted)
    try:
        print('HCCL AICPU AllToAll: 16 ranks, ' + str(INPUT_BYTES) + ' bytes/rank, ' + str(args.iterations) + ' calls', flush=True)
        print('Results: ' + str(run), flush=True)
        with (run / 'mpi.stdout').open('wb') as out, (run / 'mpi.stderr').open('wb') as err:
            process = subprocess.Popen(command, cwd=run, env=env, stdin=subprocess.DEVNULL,
                                       stdout=out, stderr=err, start_new_session=True)
            start_ticks = Path('/proc', str(process.pid), 'stat').read_text().rsplit(')', 1)[1].split()[19]
            record.update(mpi_pid=process.pid, mpi_start_ticks=start_ticks);save(run / 'result.json', record)
            ready_deadline = min(started + args.timeout, time.monotonic() + 40)
            while True:
                ready = parallel('ready', args)
                if any(item['blocked'] for item in ready):
                    raise PrelaunchBusy('Device occupancy changed before HCCL execution')
                if all(item['ready'] == 8 for item in ready):
                    break
                if process.poll() is not None or time.monotonic() >= ready_deadline:
                    raise RuntimeError('MPI rank preparation failed; inspect saved logs')
                time.sleep(0.3)
            resources = parallel('resources', args)
            if not all(item['available'] for item in resources):
                raise PrelaunchBusy('Devices became busy before GO')
            record['kernel_launch_requested'] = True;save(run / 'result.json', record)
            parallel('go', args)
            record['mpi_exit'] = process.wait(timeout=max(0.1, args.timeout - (time.monotonic() - started)))
        if record['mpi_exit'] != 0:
            raise RuntimeError('HCCL MPI exited with code ' + str(record['mpi_exit']))
        stdout = (run / 'rank-0.stdout').read_text(errors='replace')
        native = parse_native(stdout)
        record.update(native, status='PASS')
    except PrelaunchBusy as error:
        busy = True;record.update(status='BUSY_BEFORE_LAUNCH', error=str(error))
    except (Exception, KeyboardInterrupt) as error:
        record.update(status='FAIL', error_class=type(error).__name__, error=str(error))
    finally:
        if process is not None:
            for sig in (signal.SIGTERM, signal.SIGKILL):
                if process.poll() is None:
                    try:
                        current = Path('/proc', str(process.pid), 'stat').read_text().rsplit(')', 1)[1].split()[19]
                        if current == start_ticks:os.killpg(process.pid, sig)
                    except (OSError, ValueError):pass
                    try:process.wait(timeout=3)
                    except subprocess.TimeoutExpired:pass
        try:
            record['cleanup'] = parallel('cleanup', args)
            if any(item['remaining_task_processes'] for item in record['cleanup']):
                raise RuntimeError('Task processes remain')
        except Exception as error:
            busy = False;record.update(status='FAIL', cleanup_error=str(error))
        record['wall_seconds'] = time.monotonic() - started;save(run / 'result.json', record)
    if record['status'] == 'PASS':
        print(record['native_header']);print(record['native_result_row'])
        fields = ('data_size_bytes', 'aveg_time_us', 'aveg_time_ms', 'alg_bandwidth_GBps', 'check_result', 'iterations', 'warmup', 'accelerator', 'buffer_mib', 'topology')
        with (run / 'performance.csv').open('w', newline='') as stream:
            writer = csv.DictWriter(stream, fieldnames=fields);writer.writeheader();writer.writerow({key: record[key] for key in fields})
        print('Native average: ' + str(record['aveg_time_ms']) + ' ms/call; algorithm bandwidth: ' + str(record['alg_bandwidth_GBps']) + ' GB/s')
        return 0
    if busy:
        print('Environment changed before execution; waiting 600 seconds.', flush=True)
        return 75
    print('Failed; inspect ' + str(run / 'result.json'), file=sys.stderr)
    return 1


def main():
    parser = argparse.ArgumentParser(description='16-rank HCCL AICPU AllToAll; statistics are copied from HCCL stdout.', formatter_class=argparse.ArgumentDefaultsHelpFormatter)
    parser.add_argument('--iterations', type=int, default=50)
    parser.add_argument('--warmup', type=int, default=20)
    parser.add_argument('--timeout', type=int, default=600)
    parser.add_argument('--accelerator', choices=('aicpu_ts', 'aicpu', 'default'), default='aicpu_ts')
    parser.add_argument('--topology', choices=('system', 'ub-clos'), default='ub-clos')
    parser.add_argument('--buffer-mib', type=int, choices=(0, 200, 512, 1024, 2048), default=1024, help='HCCL buffer MiB; 0 keeps the library default')
    parser.add_argument('--check', action='store_true', help='check devices without launching HCCL')
    parser.add_argument('--dry-run', action='store_true', help='verify installation and print the native command; no NPU launch')
    parser.add_argument('--rank', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('--host-action', choices=('inspect', 'resources', 'prepare', 'ready', 'go', 'cleanup'), help=argparse.SUPPRESS)
    parser.add_argument('--run-id', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not 1 <= args.iterations <= 1000 or not 0 <= args.warmup <= 100 or not 30 <= args.timeout <= 600:
        parser.error('iterations must be 1..1000, warmup 0..100, timeout 30..600')
    if os.getuid() != 0:
        raise RuntimeError('Run as root on the configured benchmark hosts')
    if args.rank:return rank_main(args)
    if args.host_action:
        print(json.dumps(host_action(args)));return 0
    local = addresses()
    if HOSTS[0] not in local:
        if HOSTS[1] not in local:raise RuntimeError('This host is not in the benchmark pair')
        command = ['ssh', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes', '-o', 'ConnectTimeout=8']
        if sys.stdin.isatty():command += ['-t']
        command += ['root@' + HOSTS[0], shlex.join(['bash', '/root/run_hccl_alltoall.sh', *sys.argv[1:]])]
        return subprocess.call(command)
    inspected = parallel('inspect', args)
    if not all(item['binary_sha256'] == BINARY_SHA and item['python_present'] and item['environment_present'] and item['mpirun_present'] and item['libraries_ok'] for item in inspected):
        raise RuntimeError('CANN/HCCL installation differs from the validated environment')
    if args.dry_run:
        print(json.dumps({'status': 'DRY_RUN_OK', 'kernel_launch': False, 'hosts': list(HOSTS),
              'ranks': 16, 'native_command': native_command(args.iterations, args.warmup, args.accelerator),
              'timeout_seconds': args.timeout, 'busy_poll_seconds': 600,
              'timing_mode': 'native HCCL -t 0; host submission gaps may be included',
              'host_submission_excluded': False, 'accelerator': args.accelerator,
              'buffer_mib': args.buffer_mib, 'topology': args.topology, 'results_root': str(RESULTS)}));return 0
    if args.check:
        resources = parallel('resources', args);print(json.dumps(resources))
        return 0 if all(item['available'] for item in resources) else 75
    with (APP / 'launcher.lock').open('a+') as lock:
        while True:
            try:fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB);break
            except BlockingIOError:
                print('Another launcher is active; waiting 600 seconds.', flush=True);time.sleep(600)
        while True:
            resources = parallel('resources', args)
            if not all(item['available'] for item in resources):
                print('Requested devices are occupied; next check in 600 seconds.', flush=True)
                time.sleep(600);continue
            result = one_test(args)
            if result != 75:return result
            time.sleep(600)


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        raise SystemExit(130)
