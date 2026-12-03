#!/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3
"""Authenticated task-owned MPI bootstrap for CPU and explicitly enabled NPU probes."""
import collections
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import runpy
import shlex
import shutil
import signal
import socket
import sqlite3
import struct
import subprocess
import sys
import time

ROOT = Path('/home/ma-user/.cache/glm52-prefill-f0e03742')
RUN = ROOT / 'prefill50-20261202-1/baseline-20261203-3'
WORK = Path(__file__).resolve().parent
ORTED = '/usr/local/openmpi/bin/orted'
PYTHON = '/home/ma-user/anaconda3/envs/PyTorch-2.10.0/bin/python3'


def receive(sock):
    def exact(count):
        data = bytearray()
        while len(data) < count:
            chunk = sock.recv(count - len(data))
            if not chunk:
                raise EOFError('short frame')
            data.extend(chunk)
        return data
    length = struct.unpack('!I', exact(4))[0]
    assert 0 < length <= 16384, 'invalid frame size'
    return json.loads(exact(length))


def send(sock, value):
    payload = json.dumps(value).encode()
    assert 0 < len(payload) <= 16384
    sock.sendall(struct.pack('!I', len(payload)) + payload)


def command_from_agent(arguments):
    assert arguments and arguments[0] == '4.30.12.153', 'unexpected peer'
    tokens = shlex.split(' '.join(arguments[1:]))
    indices = [i for i, value in enumerate(tokens) if value == ORTED]
    assert len(indices) == 1, 'expected one absolute orted command'
    command = tokens[indices[0]:]
    validate_daemon(command)
    return command


def validate_daemon(command):
    assert isinstance(command, list) and 3 < len(command) < 128
    assert command[0] == ORTED
    assert all(isinstance(x, str) and 0 < len(x) <= 4096 and '\0' not in x for x in command)
    seen = {}
    i = 1
    while i < len(command):
        if command[i] == '--daemonize':
            i += 1
            continue
        assert command[i] in ('-mca', '--mca') and i + 2 < len(command), 'unexpected daemon argument'
        key, value = command[i + 1:i + 3]
        assert key.replace('_', '').isalnum() and key not in seen, 'invalid MCA key'
        seen[key] = value
        i += 3
    assert seen.get('orte_tmpdir_base') == str(WORK / 'mpi-tmp')
    assert seen.get('plm_rsh_agent') == str(WORK / 'mpi_agent.py')
    assert seen.get('ess') == 'env'
    assert seen.get('oob_tcp_if_include') == 'ens0f0'
    assert seen.get('btl_tcp_if_include') == 'ens0f0'
    # The HNP must be this task's node0, with a loopback channel also allowed.
    assert '4.30.108.8' in seen.get('orte_hnp_uri', '')


def export_status():
    work = RUN / 'parallel-export-1'
    state = json.loads((work / 'status.json').read_text())
    result = {
        'status': state['status'],
        'profile_counts': dict(collections.Counter(x['status'] for x in state['profiles'].values())),
        'ready_databases': [
            {'profile': name, 'databases': row.get('databases', [])[:1]}
            for name, row in state['profiles'].items() if row['status'] == 'PASS'
        ],
    }
    groups = {row['pid'] for row in state['profiles'].values() if row['status'] == 'RUNNING'}
    def snapshot():
        processes = {}
        for path in Path('/proc').glob('[0-9]*/stat'):
            try:
                fields = path.read_text().rsplit(')', 1)[1].split()
                if path.stat().st_uid == os.getuid() and int(fields[3]) in groups and fields[0] != 'Z':
                    processes[int(path.parent.name)] = (fields[19], int(fields[11]) + int(fields[12]))
            except (OSError, ValueError):
                pass
        return processes
    before = snapshot()
    time.sleep(1)
    after = snapshot()
    hot = [(pid, row[1] - before[pid][1]) for pid, row in after.items() if pid in before and before[pid][0] == row[0] and row[1] > before[pid][1]]
    result['active_parser_processes'] = len(hot)
    result['parser_cpu_ticks_delta_1s'] = sum(delta for _, delta in hot)
    result['debug_tools'] = {name: shutil.which(name) for name in ('py-spy', 'gdb', 'perf')}
    result['parser_progress'] = []
    for name in state['profiles']:
        logs = sorted((work / name / 'mindstudio_profiler_log').glob('collection_device_*.log'))
        if not logs:
            continue
        path = logs[0]
        with path.open('rb') as stream:
            stream.seek(max(0, path.stat().st_size - 12000))
            tail = stream.read().decode(errors='replace')
        stages = re.findall(r'([A-Za-z_]+) process data finished, execute time is ([0-9.]+) s', tail)
        result['parser_progress'].append({'profile': name, 'log_mtime': path.stat().st_mtime, 'completed_stages': [{'name': key, 'seconds': float(seconds)} for key, seconds in stages[-2:]], 'missing_host_tasks': [int(x) for x in re.findall(r'(\d+) task items not found in host task', tail)][-1:], 'tail_error_count': tail.count('[ERROR]')})
    if result['ready_databases']:
        first = result['ready_databases'][0]['databases']
        if first:
            path = Path(first[0]['path'])
            with sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True) as db:
                tables = {x[0] for x in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                result['database_schema'] = {
                    name: [x[1] for x in db.execute('PRAGMA table_info(' + name + ')')]
                    for name in ('TASK', 'COMMUNICATION_OP', 'COMMUNICATION_TASK_INFO', 'COMPUTE_TASK_INFO', 'STRING_IDS', 'ENUM_HCCL_DATA_TYPE') if name in tables
                }
    return result


def owned_processes():
    found = []
    for entry in Path('/proc').iterdir():
        if not entry.name.isdecimal():
            continue
        try:
            if entry.stat().st_uid != os.getuid():
                continue
            args = (entry / 'cmdline').read_bytes().decode().split('\0')[:-1]
            daemon = str(WORK / 'mpi-tmp') in args and str((entry / 'exe').resolve()) == ORTED
            rank = str(WORK / 'rank_probe.py') in args
            binary = str((entry / 'exe').resolve()) in {str(ROOT / 'hccltest-build-1/src/bin/all_gather_test'), str(ROOT / 'tilexr-25ea3197-build-1/install-2/bin/tilexr_collective_perf'), str(ROOT / 'benchmark-opt-96m16p-1/build-arbitrary-1/aiv_urma_tilexr')}
            marked = binary and ('GLM52_MPI_OWNED_RUN=' + str(WORK)).encode() in (entry / 'environ').read_bytes().split(b'\0')
            if daemon or rank or marked:
                stat = (entry / 'stat').read_text().rsplit(')', 1)[1].split()
                if stat[0] != 'Z':
                    found.append((int(entry.name), stat[19]))
        except (OSError, UnicodeError):
            continue
    return found


def cleanup():
    signalled = []
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for pid, start in owned_processes():
            try:
                current = Path('/proc', str(pid), 'stat').read_text().rsplit(')', 1)[1].split()
                if current[19] == start:
                    os.kill(pid, sig)
                    signalled.append(pid)
            except FileNotFoundError:
                pass
            except ProcessLookupError:
                pass
        deadline = time.monotonic() + 2
        while owned_processes() and time.monotonic() < deadline:
            time.sleep(0.1)
    return {'signalled_task_pids': sorted(set(signalled)), 'remaining_task_processes': len(owned_processes())}


def rank_records():
    return [json.loads(p.read_text()) for p in sorted(WORK.glob('rank-*.json'))]


def rpc(config, operation, **fields):
    with socket.create_connection(('4.30.12.153', config['port']), timeout=8, source_address=('4.30.108.8', 0)) as sock:
        sock.settimeout(40)
        send(sock, {'token': config['token'], 'operation': operation, **fields})
        response = receive(sock)
        assert response.get('ok'), 'MPI relay request failed'
        return response


def server(config):
    launches = 0
    result = {'kernel_launch_requested': bool(config.get('kernel_launch_requested')), 'rank': 1}
    try:
        with socket.socket() as listener:
            listener.bind(('4.30.12.153', config['port']))
            listener.listen(4)
            listener.settimeout(310 if config.get('kernel_launch_requested') else 110)
            (WORK / 'server-ready.json').write_text(json.dumps({'pid': os.getpid(), 'port': config['port']}))
            deadline = time.monotonic() + (310 if config.get('kernel_launch_requested') else 110)
            while time.monotonic() < deadline:
                listener.settimeout(max(0.1, deadline - time.monotonic()))
                connection, address = listener.accept()
                with connection:
                    connection.settimeout(10)
                    if address[0] != '4.30.108.8':
                        continue
                    request = receive(connection)
                    assert hmac.compare_digest(request.pop('token', ''), config['token'])
                    operation = request.pop('operation')
                    if operation == 'ping':
                        assert not request
                        send(connection, {'ok': True})
                    elif operation == 'launch':
                        assert launches == 0 and set(request) == {'command'}
                        command = request['command']
                        validate_daemon(command)
                        launches += 1
                        env = os.environ.copy()
                        env['PATH'] = '/usr/local/openmpi/bin:' + env.get('PATH', '')
                        env['LD_LIBRARY_PATH'] = '/usr/local/openmpi/lib:' + env.get('LD_LIBRARY_PATH', '')
                        with (WORK / 'daemon.stdout').open('wb') as out, (WORK / 'daemon.stderr').open('wb') as err:
                            child = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=err, start_new_session=True)
                            try:
                                code = child.wait(timeout=25)
                            except subprocess.TimeoutExpired:
                                os.killpg(child.pid, signal.SIGKILL)
                                code = child.wait(timeout=5)
                        send(connection, {'ok': code == 0, 'daemon_exit': code})
                    elif operation == 'finish':
                        assert not request
                        result.update(records=rank_records(), cleanup=cleanup(), exports=export_status(), launches=launches)
                        send(connection, {'ok': True, **result})
                        break
                    else:
                        raise AssertionError('unexpected relay operation')
            else:
                raise TimeoutError('relay deadline')
        result['status'] = 'PASS' if launches == 1 else 'NO_LAUNCH'
    finally:
        result['final_cleanup'] = cleanup()
        (WORK / 'server-result.json').write_text(json.dumps(result))
    print(json.dumps(result))


def launch(config):
    deadline = time.monotonic() + 20
    while True:
        try:
            rpc(config, 'ping')
            break
        except (OSError, EOFError):
            if time.monotonic() > deadline:
                raise TimeoutError('relay not ready')
            time.sleep(0.3)
    result = {'kernel_launch_requested': bool(config.get('kernel_launch_requested')), 'observed_unix': time.time()}
    try:
        env = os.environ.copy()
        env['PATH'] = '/usr/local/openmpi/bin:' + env.get('PATH', '')
        env['LD_LIBRARY_PATH'] = '/usr/local/openmpi/lib:' + env.get('LD_LIBRARY_PATH', '')
        command = ['/usr/local/openmpi/bin/mpirun', '--host', '4.30.108.8:8,4.30.12.153:8', '-np', '16', '--bind-to', 'none', '--map-by', 'ppr:8:node', '--mca', 'oob_tcp_if_include', 'ens0f0', '--mca', 'btl_tcp_if_include', 'ens0f0', '--mca', 'plm_rsh_no_tree_spawn', '1', '--mca', 'plm_rsh_agent', str(WORK / 'mpi_agent.py'), '--mca', 'orte_tmpdir_base', str(WORK / 'mpi-tmp'), PYTHON, str(WORK / 'rank_probe.py')]
        with (WORK / 'launcher.stdout').open('wb') as out, (WORK / 'launcher.stderr').open('wb') as err:
            child = subprocess.Popen(command, env=env, stdin=subprocess.DEVNULL, stdout=out, stderr=err, start_new_session=True)
            try:
                code = child.wait(timeout=260 if config.get('kernel_launch_requested') else 55)
            except subprocess.TimeoutExpired:
                os.killpg(child.pid, signal.SIGTERM)
                try:
                    code = child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    os.killpg(child.pid, signal.SIGKILL)
                    code = child.wait(timeout=5)
        result.update(launcher_exit=code, records=rank_records())
    finally:
        try:
            result['peer'] = rpc(config, 'finish')
        finally:
            result['cleanup'] = cleanup()
            result['exports'] = export_status()
            records = result.get('records', []) + result.get('peer', {}).get('records', [])
            rank_layout = sorted((x['rank'], x['local_rank'], x['size']) for x in records)
            expected = [(rank, rank % 8, 16) for rank in range(16)]
            workload_ok = all(x.get('test_exit', 0) == 0 for x in records)
            result['status'] = 'PASS' if result.get('launcher_exit') == 0 and rank_layout == expected and workload_ok and result['cleanup']['remaining_task_processes'] == 0 and result.get('peer', {}).get('cleanup', {}).get('remaining_task_processes') == 0 else 'FAIL'
            (WORK / 'client-result.json').write_text(json.dumps(result))
    print(json.dumps(result))
    return result['status'] == 'PASS'


def main():
    config = json.loads((WORK / 'config.json').read_text())
    receipt = json.loads((RUN / 'launch-receipt.json').read_text())
    assert hashlib.sha256(Path('/proc/sys/kernel/random/boot_id').read_bytes().strip()).hexdigest() == receipt['boot_sha256']
    if config.get('kernel_launch_requested'):
        setup = 'source /usr/local/Ascend/cann-9.2.2/set_env.sh >/dev/null 2>&1\nexec /usr/bin/env -0'
        environment = subprocess.run(['/bin/bash', '--noprofile', '--norc', '-c', setup], capture_output=True, timeout=15, check=True).stdout
        for entry in environment.split(b'\0'):
            if b'=' not in entry:
                continue
            name, value = entry.decode().split('=', 1)
            if name in ('PATH', 'LD_LIBRARY_PATH', 'PYTHONPATH') or name.startswith(('ASCEND_', 'CANN_', 'HCCL_', 'TOOLCHAIN_')):
                os.environ[name] = value
        os.environ.update({'LD_LIBRARY_PATH': '/usr/local/Ascend/driver/lib64/driver:/usr/local/openmpi/lib:' + os.environ.get('LD_LIBRARY_PATH', ''), 'HCCL_IF_IP': config['ip'], 'HCCL_SOCKET_IFNAME': 'ens0f0', 'HCCL_CONNECT_TIMEOUT': '180', 'HCCL_EXEC_TIMEOUT': '180', 'HCCL_BUFFSIZE': '2048', 'GLM52_MPI_OWNED_RUN': str(WORK)})
    if config.get('kernel_launch_requested') and sys.argv[1:] in (['server'], ['launch']):
        helpers = runpy.run_path(str(WORK / 'resource_probe.py'))
        devices = helpers['probe_devices'](1 if config['ip'] == '4.30.12.153' else 0)
        (WORK / 'launch-resources.json').write_text(json.dumps({'observed_unix': time.time(), 'devices': devices}))
        assert all(row['allowed'] for row in devices), 'NPU occupancy changed immediately before launch'
    if sys.argv[1:] == ['server']:
        server(config)
        return True
    if sys.argv[1:] == ['launch']:
        return launch(config)
    command = command_from_agent(sys.argv[1:])
    (WORK / 'agent-command.json').write_text(json.dumps(command))
    return rpc(config, 'launch', command=command)['daemon_exit'] == 0


if __name__ == '__main__':
    try:
        success = main()
    except Exception as error:
        import traceback
        frames = traceback.extract_tb(error.__traceback__)
        result = {'status': 'FAIL', 'kernel_launch_requested': bool(json.loads((WORK / 'config.json').read_text()).get('kernel_launch_requested')), 'error_class': type(error).__name__, 'locations': [{'function': f.name, 'line': f.lineno} for f in frames if f.filename == __file__][-3:], 'cleanup': cleanup()}
        try:
            result['exports'] = export_status()
        except Exception as export_error:
            result['export_status_error'] = type(export_error).__name__
        (WORK / 'last-error.json').write_text(json.dumps(result))
        print(json.dumps(result))
        raise SystemExit(1)
    raise SystemExit(0 if success else 1)
