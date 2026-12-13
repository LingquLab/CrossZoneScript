import ast
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from combine_timer_failure_capture import inject_worker, install, install_trace_capture


class CaptureTests(unittest.TestCase):
    def test_actual_generated_worker_and_embedded_installer_compile(self):
        worker=Path(__file__).with_name('pod2_stage_capability_worker.py').read_text(encoding='utf-8')
        result=inject_worker(worker, trace_lanes=True);compile(result,'actual-generated-worker','exec')
        tree=ast.parse(result)
        calls=[n for n in ast.walk(tree) if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=='compile'
            and len(n.args)>1 and isinstance(n.args[1],ast.Constant) and n.args[1].value=='combine-timer-capture']
        self.assertEqual(len(calls),1)
        source=ast.literal_eval(calls[0].args[0]);namespace={};exec(compile(source,'embedded-installer','exec'),namespace)
        self.assertIn('install',namespace)
        self.assertIn('install_trace_capture',namespace)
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

    def test_trace_capture_preserves_failure_and_records_both_reads(self):
        failure = ValueError('rank 25 lane 1: invalid kernel clock range 10, 0')

        def reject(raw, rank):
            raise failure

        raw = [1, 2, 3, 4, 4, 10, 0, 11, 12, 4, 0, 0]
        device_values = list(raw)
        device_values[6] = 13

        class Timer:
            device = 'npu'

            def index_select(self, dim, offsets):
                self.asserted_indices = offsets
                values = [device_values[i] for i in offsets]
                return SimpleNamespace(cpu=lambda: SimpleNamespace(tolist=lambda: values))

        module = SimpleNamespace(allocate_timer=lambda device: Timer(), decode=reject,
                                 TOTAL_BUFFER_SIZE=12, N_CORE_COUNT=2, COUNTERS_PER_CORE=5, VERSION_OFFSET=4,
                                 TIMER_PROTOCOL_VERSION=4, FIXED_NAMES=['kernel', 'output_sync'],
                                 N_TIMING_COUNTER=10, DYNAMIC_ITER_PER_CORE=1, DYNAMIC_NAMES=['reduce'])
        torch = SimpleNamespace(tensor=lambda indices, **kw: indices, int64='int64')
        with tempfile.TemporaryDirectory() as directory, patch.dict('sys.modules', {'torch': torch}):
            install_trace_capture(module, directory)
            timer = module.allocate_timer('npu')
            with self.assertRaises(ValueError) as caught:
                module.decode(raw, 25)
            self.assertIs(caught.exception, failure)
            evidence = json.loads((Path(directory) / 'combine-trace-invalid-rank0025.json').read_text())
            self.assertEqual(timer.asserted_indices, [5, 6, 7, 8, 9])
            self.assertEqual(evidence['invalid_lane_ids'], [1])
            lane, = evidence['lanes']
            self.assertEqual(lane['full_cpu_copy'], [10, 0, 11, 12, 4])
            self.assertEqual(lane['device_gather'], [10, 13, 11, 12, 4])


if __name__=='__main__':unittest.main()
