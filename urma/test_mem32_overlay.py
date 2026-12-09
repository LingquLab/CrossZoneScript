"""核对单例选择、源码基线保护与控制器筛选，设备正确性仍由实机payload校验确认。"""
import json
import hashlib
from pathlib import Path
import tempfile
import unittest
from mem32_overlay import baseline_bytes,select_case,transform
from pod_prepare_mem32_canary import CASE,single_case_controller


class Mem32Tests(unittest.TestCase):
    def test_accepts_only_line_ending_differences(self):
        source=b'first\nsecond\n';expected=hashlib.sha256(source).hexdigest()
        self.assertEqual(baseline_bytes(source.replace(b'\n',b'\r\n'),expected,'test'),source)
        with self.assertRaisesRegex(AssertionError,'BASE_SOURCE_CHANGED'):
            baseline_bytes(b'other\r\nsecond\r\n',expected,'test')
    def test_matrix_selection(self):
        cases=json.loads(Path(__file__).with_name('nightly_cases.json').read_text())['cases']
        selected=[c for c in cases if c.get('native_suite')!='burst' and select_case(c)]
        self.assertEqual(len(selected),204)
        canaries=[c for c in selected if c['name']==CASE]
        self.assertEqual(len(canaries),1)
        self.assertEqual(canaries[0]['mesh_transport'],'all_mem')
        self.assertEqual(canaries[0]['world'],64)

    def test_single_case_excludes_unselected_phase_cases(self):
        text=single_case_controller(Path(__file__).with_name('pod_run_grouped_nightly.py').read_text())
        self.assertIn("excluded=[n for n in plan['phases'][first['phase']]['specs'] if n not in names]",text)
        self.assertIn("if name not in args['selected_case_names']:continue",text)
        self.assertIn("r.get('nightly_cases')==matrix_expected",text)
        self.assertIn("assert expected==1",text)

    def test_rejects_unverified_source_before_writing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);(root/'host').mkdir();path=root/'host/plan.cpp';path.write_text('modified')
            with self.assertRaisesRegex(AssertionError,'BASE_SOURCE_CHANGED'):
                transform(root)
            self.assertEqual(path.read_text(),'modified')


if __name__=='__main__':
    unittest.main()
