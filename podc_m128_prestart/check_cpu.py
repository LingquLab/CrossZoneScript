"""Exercise startup ordering and failure cleanup without loading Torch or an NPU."""
import ast
import contextlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
from unittest.mock import patch

import build
import execute
import gate

sys.path.append(str(Path(__file__).parent.parent / 'podc_m128_retry'))
import lease
import run_server
from check_summary_cpu import records


def check_gate():
    class NPU:
        def is_initialized(self):
            return False
    with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, RANK='0'):
        errors = []
        def worker():
            try:
                gate.wait(NPU(), directory, 'test', timeout=3, interval=.005)
            except Exception as exc:
                errors.append(exc)
        thread = threading.Thread(target=worker)
        thread.start()
        folder = Path(directory) / 'results/test'
        until = time.monotonic() + 2
        while not (folder / 'rank0000-cpu-ready.json').exists():
            assert time.monotonic() < until
            time.sleep(.005)
        assert thread.is_alive() and not (folder / 'rank0000-released.json').exists()
        ready = json.loads((folder / 'rank0000-cpu-ready.json').read_text())
        assert ready['npu_initialized'] is False
        signal = folder / 'node0-start.tmp'
        signal.write_text(json.dumps(dict(run_id='test', node=0, resource_gate_passed=True)))
        signal.replace(folder / 'node0-start.json')
        thread.join(2)
        assert not thread.is_alive() and not errors
        assert (folder / 'rank0000-released.json').is_file()
    for condition in ['initialized', 'timeout', 'abort']:
        with tempfile.TemporaryDirectory() as directory, patch.dict(os.environ, RANK='0'):
            folder = Path(directory) / 'results/test'
            folder.mkdir(parents=True)
            if condition == 'abort':
                (folder / 'abort-request.json').write_text('{}')
            npu = NPU()
            if condition == 'initialized':
                npu.is_initialized = lambda: True
            try:
                gate.wait(npu, directory, 'test', timeout=0)
            except (AssertionError, RuntimeError, TimeoutError):
                pass
            else:
                raise AssertionError(condition)
            assert not (folder / 'rank0000-released.json').exists()


def check_source():
    bundle = build.files()
    original = Path(__file__).parent.parent / 'podc_m128_retry/worker.py'
    def main_body(source):
        return ast.dump(next(node for node in ast.parse(source).body if isinstance(node, ast.FunctionDef) and node.name == 'main'))
    assert main_body(bundle['worker.py']) == main_body(original.read_text())
    assert 'wait(torch.npu,ROOT,args.run_id)' in bundle['worker.py']
    assert bundle['worker.py'].index('wait(torch.npu,ROOT,args.run_id)') < bundle['worker.py'].rindex('raise SystemExit(main())')
    code = execute.source()
    ast.parse(code)
    # Check embedded remote scripts after the complete serialization round trip.
    for node in ast.walk(ast.parse(code)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == 'ssh' and isinstance(node.args[1], ast.Constant):
            ast.parse(node.args[1].value)


class Client:
    def __init__(self):
        self.returncode = None
    def poll(self):
        return self.returncode
    def wait(self, timeout):
        self.returncode = 0
        return 0
    def communicate(self, timeout):
        self.returncode = 0
        return 'RUN_EXIT 0', ''


def check_controller(fail):
    events = []
    clients = []
    rows = records(256)
    def create(*args, **kwargs):
        client = Client()
        clients.append(client)
        events.append('spawn')
        return client
    count = 0
    def line(proc, timeout):
        nonlocal count
        count += 1
        if count <= 8:
            events.append('CPU_READY')
            return 'CPU_READY'
        return 'LEASE_READY'
    def occupancy():
        events.append('occupancy')
        assert events.count('CPU_READY') == 8
        return dict(safe_to_use=True, summary=dict(idle=64, busy=0, unknown=0))
    def send(proc, message):
        events.append(message)
        if message == 'RUN':
            assert events.count('CPU_READY') == 8 and 'occupancy' in events
    def collect(host, node, run):
        return dict(rows=rows[node*8:(node+1)*8], log='worker.log', abort_request=None)
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        (root / 'offline-state.json').write_text(json.dumps(dict(pass_=True, commit=build.COMMIT,
            nodes=[dict(host=host, pass_=True) for host in run_server.controller.HOSTS])))
        with patch.object(run_server, 'ROOT', root), patch.object(run_server, 'cleanup', return_value=[dict(host=h, active_task_processes=[]) for h in run_server.controller.HOSTS]) as clean, patch.object(run_server.subprocess, 'Popen', side_effect=create), patch.object(run_server, 'line', side_effect=line), patch.object(run_server, 'send', side_effect=send), patch.object(run_server.controller, 'collect', side_effect=collect), patch.object(run_server.controller, 'occupancy', side_effect=occupancy), patch.object(run_server, 'WAIT_SECONDS', -1 if fail else 1800), contextlib.redirect_stdout(io.StringIO()) as capture:
            assert run_server.main() == int(fail)
            assert clean.call_count == 2
        state = json.loads(capture.getvalue())
        assert state['cpu_ready_rank_count'] == 64 and state['pass_'] is (not fail)
        assert events.count('RUN') == (0 if fail else 8)
        assert events.count('STOP') == (8 if fail else 0)
        assert len(state['cleanup']) == 8
        if not fail:
            assert state['case']['metrics']['mean_us'] == 187.5


def check_partial_gate():
    events = []
    clients = [Client() for _ in range(8)]
    responses = iter(['LEASE_READY'] * 7 + ['LEASE_BUSY'] + ['RELEASED'] * 7 + ['LEASE_READY'] * 8)
    with tempfile.TemporaryDirectory() as directory, patch.object(run_server, 'ROOT', Path(directory)), patch.object(run_server, 'send', side_effect=lambda proc, msg: events.append(msg)), patch.object(run_server, 'line', side_effect=lambda proc, timeout: next(responses)), patch.object(run_server.time, 'sleep'), patch.object(run_server.controller, 'occupancy', return_value=dict(safe_to_use=True, summary=dict(idle=64, busy=0, unknown=0))):
        run_server.acquire(clients, {}, lambda: None)
    assert events == ['TRY'] * 8 + ['RELEASE'] * 7 + ['TRY'] * 8 + ['RUN'] * 8


def check_host_lease(stop):
    events = []
    client = Client()
    messages = iter(['STOP'] if stop else ['TRY', 'RELEASE', 'TRY', 'RUN'])
    ready = [dict(rank=rank, run_id='test', npu_initialized=False) for rank in range(8)]
    def inspect():
        events.append('occupancy')
        assert 'cpu_ready' in events
        return dict(all_idle=True)
    def evidence(run, node):
        events.append('cpu_ready')
        return dict(ready=ready)
    def mark(run, name, value):
        events.append(name)
        if name == 'abort-request.json':
            client.returncode = 75
    def monitor(*args):
        events.append('monitor')
        client.returncode = 0
        return 0
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        with patch.object(lease, 'ROOT', root), patch.object(lease, 'open', side_effect=lambda path, mode: open(root / 'lock', mode), create=True), patch.object(lease.sys, 'argv', ['lease.py', 'm128', '256', 'baseline', 'test', '0', '37913']), patch.object(lease.subprocess, 'check_output', return_value='{"Running":true,"Pid":1}'), patch.object(lease.subprocess, 'Popen', return_value=client), patch.object(Path, 'readlink', return_value=Path('pid:[1]')), patch.object(lease, 'evidence', side_effect=evidence), patch.object(lease, 'inspect_devices', side_effect=inspect), patch.object(lease, 'coordinator_available', return_value=True), patch.object(lease, 'command', side_effect=lambda timeout: next(messages)), patch.object(lease, 'mark', side_effect=mark), patch.object(lease, 'monitor', side_effect=monitor), patch.object(lease.signal, 'signal'), contextlib.redirect_stdout(io.StringIO()) as capture:
            # Popen.wait is used only for cleanup on the STOP path.
            client.wait = lambda timeout: client.returncode
            assert lease.main() == (75 if stop else 0)
        output = capture.getvalue()
        assert output.startswith('CPU_READY\n')
        if stop:
            assert events == ['cpu_ready', 'abort-request.json']
        else:
            assert output == 'CPU_READY\nLEASE_READY\nRELEASED\nLEASE_READY\nRUN_EXIT 0\n'
            assert events == ['cpu_ready', 'occupancy', 'occupancy', 'node0-start.json', 'monitor']


def check_live_control_pipe():
    child = '''import select,sys,time
assert sys.stdin.readline().strip()=='RUN'
time.sleep(.1)
if select.select([sys.stdin],[],[],0)[0] and not sys.stdin.readline():raise SystemExit(37)
print('RUN_EXIT 0')
'''
    for old in [True, False]:
        proc = subprocess.Popen([sys.executable, '-B', '-c', child], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        proc.stdin.write('RUN\n')
        proc.stdin.flush()
        if old:
            proc.communicate(timeout=5)
            assert proc.returncode == 37, 'Regression fixture must reproduce premature EOF'
        else:
            result = run_server.wait_lease(proc)
            assert result['exit_code'] == 0 and 'RUN_EXIT 0' in result['stdout_tail']


if __name__ == '__main__':
    check_gate()
    check_source()
    check_controller(False)
    check_controller(True)
    check_partial_gate()
    check_host_lease(False)
    check_host_lease(True)
    check_live_control_pipe()
    print(json.dumps(dict(pass_=True, npu_initialized=False, checks=[
        'unchanged m128 computation and validation', 'CPU gate blocks until permission',
        'initialization/abort/timeout rejects release', 'all workers ready before occupancy polling',
        'resource locks required before RUN', 'partial leases released before retry',
        'wait timeout stops own prestarted workers', 'original 64-rank performance summary',
        'real subprocess reproduces old EOF and verifies live control pipe'])))
