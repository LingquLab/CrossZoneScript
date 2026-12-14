"""Validate generated dataflag startup and stop-on-kernel-failure without NPUs."""
import ast
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import types
from unittest.mock import patch

import payload
sys.path.insert(0, str(Path(__file__).parent.parent / 'podc_dataflag_compare'))
import controller
from check_retry_cpu import rows


def scenario(fail):
    bundle = payload.files()
    module = types.ModuleType('generated_server')
    module.__file__ = '/temporary/run_server.py'
    exec(compile(bundle['run_server.py'], module.__file__, 'exec'), module.__dict__)
    data = rows(256, 'dataflag')
    if fail:
        for row in data:
            row.update(pass_=False, stage='correctness', megamoe_kernel_completed=False)
        data[0].update(error_type='RuntimeError', error_head='AICore exception 507015', error='trap instruction')
    class Client:
        returncode = None
        def poll(self):
            return self.returncode
        def wait(self, timeout):
            self.returncode = int(fail)
            return self.returncode
        def communicate(self, timeout):
            return 'RUN_EXIT ' + str(self.returncode), ''
    events = []
    count = 0
    def line(proc, timeout):
        nonlocal count
        count += 1
        events.append('CPU_READY' if count <= 8 else 'LEASE_READY')
        return events[-1]
    def occupancy():
        assert events.count('CPU_READY') == 8
        return dict(safe_to_use=True, summary=dict(idle=64, busy=0, unknown=0))
    def collect(host, node, run):
        return dict(rows=data[node*8:(node+1)*8], abort_request=None, log='worker.log', kernel_indicators=[])
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        (root / 'offline-state.json').write_text(json.dumps(dict(pass_=True, commit=payload.COMMIT, nodes=[])))
        with patch.object(module, 'ROOT', root), patch.object(module, 'cleanup', return_value=[dict(host=h, active_task_processes=[]) for h in controller.HOSTS]), patch.object(module.subprocess, 'Popen', side_effect=lambda *args, **kwargs: Client()) as spawn, patch.object(module, 'line', side_effect=line), patch.object(module, 'send', side_effect=lambda proc, msg: events.append(msg)), patch.object(controller, 'occupancy', side_effect=occupancy), patch.object(controller, 'collect', side_effect=collect), contextlib.redirect_stdout(io.StringIO()) as capture:
            assert module.main() == int(fail)
        state = json.loads(capture.getvalue())
        assert state['branch'] == 'dataflag' and state['commit'] == payload.COMMIT
        assert spawn.call_count == 8 and state['rank_count'] == 64
        assert events.count('CPU_READY') == events.count('RUN') == 8
        assert state['classification']['kind'] == ('kernel_execution_failure_suspected' if fail else 'completed')
        saved = json.loads(Path(state['rank_records']).read_text())
        assert sum(len(node['rows']) for node in saved) == 64
        if fail:
            assert state['classification']['kernel_launch_requested'] and not state['classification']['retry']
            assert 'case' not in state
        else:
            assert state['case']['metrics']['mean_us'] == 187.5


if __name__ == '__main__':
    bundle = payload.files()
    original = (Path(__file__).parent.parent / 'podc_dataflag_compare/worker.py').read_text()
    def main_ast(code):
        return ast.dump(next(node for node in ast.parse(code).body if isinstance(node, ast.FunctionDef) and node.name == 'main'))
    assert main_ast(bundle['worker.py']) == main_ast(original)
    assert "finished(data['rows'], node, 'dataflag', 256)" in bundle['lease.py']
    assert "abort=folder/'abort-request.json'" in bundle['controller.py']
    scenario(False)
    scenario(True)
    print(json.dumps(dict(pass_=True, npu_initialized=False, checks=[
        'unchanged original dataflag correctness and measurement body', 'dataflag artifact and branch binding',
        'CPU readiness before resource checks', 'fixed control channel', 'strict original 64-rank summary',
        'kernel fault stops after one case and retains records'])))
