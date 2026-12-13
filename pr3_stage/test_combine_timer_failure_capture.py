import ast
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from combine_timer_failure_capture import install,inject_worker


class CaptureTests(unittest.TestCase):
    def test_actual_generated_worker_and_embedded_installer_compile(self):
        worker=Path(__file__).with_name('pod2_stage_capability_worker.py').read_text(encoding='utf-8')
        result=inject_worker(worker);compile(result,'actual-generated-worker','exec')
        tree=ast.parse(result)
        calls=[n for n in ast.walk(tree) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=='compile'
            and len(n.args)>1 and isinstance(n.args[1],ast.Constant) and n.args[1].value=='combine-timer-capture']
        self.assertEqual(len(calls),1)
        source=ast.literal_eval(calls[0].args[0]);namespace={};exec(compile(source,'embedded-installer','exec'),namespace)
        self.assertIn('install',namespace)
        self.assertNotIn('inject_worker',namespace)
    def test_original_error_and_raw_values_preserved(self):
        def reject(rows,rank):raise ValueError(f'rank {rank} lane 1: invalid native combine timer')
        with tempfile.TemporaryDirectory() as directory:
            module=SimpleNamespace(TIMER_PROTOCOL_VERSION=4,summarize_combine_rows=reject)
            install(module,directory);rows=[[4,10,20,0,0],[0,0,0,0,0]]
            with self.assertRaisesRegex(ValueError,'rank 11 lane 1'):module.summarize_combine_rows(rows,11)
            data=json.loads((Path(directory)/'combine-timer-invalid-rank0011.json').read_text())
            self.assertEqual(data['invalid_lanes'],[dict(lane=1,values=rows[1])])
            self.assertTrue(data['decoder_error_preserved'])
    def test_valid_decoder_result_not_changed_or_logged(self):
        with tempfile.TemporaryDirectory() as directory:
            expected=dict(combine_envelope_us=123)
            module=SimpleNamespace(summarize_combine_rows=lambda rows,rank:expected)
            install(module,directory)
            self.assertIs(module.summarize_combine_rows([[4,10,20]],0),expected)
            self.assertEqual(list(Path(directory).iterdir()),[])


if __name__=='__main__':unittest.main()
