import pathlib
import unittest
from unittest.mock import patch
from baseline64_contract import validate

SOURCE = pathlib.Path(__file__).with_name('fused_c939_baseline64_perf_remote.py').read_text()

class ActualDriverContract(unittest.TestCase):
    def test_candidate_prerequisite_tracks_v3(self):
        gate=pathlib.Path(__file__).with_name('core16x40_mapping_gate.py').read_text()
        artifact=pathlib.Path(__file__).with_name('core16x40_artifact_preflight.py').read_text()
        self.assertIn('probe-quant-fused-c93976d-baseline-perf-bs64-host79-20261206-v3/expert/group-BS64',artifact)
        self.assertIn('historical_wrapper_status',gate)
        self.assertNotIn("v['status']=='PASSED_64'",gate)
    def test_actual_driver(self):
        self.assertEqual(validate(SOURCE,64,'expert')['num_tokens'],64)
    def test_windows_runner_remote_posix_paths(self):
        with patch('baseline64_contract.pathlib.Path', pathlib.PureWindowsPath):
            result=validate(SOURCE,64,'expert')
        self.assertEqual(result['target'], '/root/deepep-build-validation/probe-quant-fused-c93976d-baseline-perf-bs64-host79-20261206-v3/expert/group-BS64')
    def test_old_broad_replace_bug(self):
        bad=SOURCE.replace('compact-sender-fusion-00c508b-parent-perf-bs32-', 'compact-sender-fusion-00c508b-parent-baseline-perf-bs64-')
        with self.assertRaises(AssertionError):validate(bad,64,'expert')
    def test_wrong_target_group(self):
        with self.assertRaises(AssertionError):validate(SOURCE.replace("TARGET=MATRIX/'group-BS64'", "TARGET=MATRIX/'group-BS32'"),64,'expert')
    def test_wrong_batch(self):
        with self.assertRaises(AssertionError):validate(SOURCE,32,'expert')
    def test_wrong_mode(self):
        with self.assertRaises(AssertionError):validate(SOURCE,64,'shared')
    def test_wrong_launch_shape(self):
        with self.assertRaises(AssertionError):validate(SOURCE.replace("'--num-tokens',str(B)","'--num-tokens','32'"),64,'expert')
    def test_clock_drift(self):
        with self.assertRaises(AssertionError):validate(SOURCE.replace("'--clock-align-interval-us','200'", "'--clock-align-interval-us','400'"),64,'expert')
    def test_no_busy_polling(self):
        with self.assertRaises(AssertionError):validate(SOURCE.replace("'--wait-timeout','0'", "'--wait-timeout','120'"),64,'expert')
    def test_wrapper_drift(self):
        with self.assertRaises(AssertionError):validate(SOURCE.replace('matrix-audit-runner/fused_c939_baseline64_perf_entry.py','matrix-audit-runner/wrong.py'),64,'expert')

if __name__ == '__main__':unittest.main()
