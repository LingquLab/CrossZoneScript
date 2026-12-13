import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

from combine_timer_failure_capture import install


class CaptureTests(unittest.TestCase):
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
