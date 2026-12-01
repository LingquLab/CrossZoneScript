"""Offline unit tests for ep32_perf scripts (no SSH, no NPU)."""
import pathlib, unittest, json, sys, ast

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import run_candidate_perf as rcp


class Ep32PerfOfflineTests(unittest.TestCase):
    def test_all_python_files_compile(self):
        for p in sorted(ROOT.glob('*.py')):
            src = p.read_text(encoding='utf-8')
            compile(src, str(p), 'exec')
            ast.parse(src)

    def test_validate_perf_report_accepts_valid(self):
        rep = {
            'status': 'completed', 'world_size': 32, 'case_count': 1, 'result_count': 1,
            'all_results_explicitly_passed': True, 'skip_check': False, 'skip_perf_test': False,
            'trace_ops': False, 'seed': 20261128,
            'results': [{
                'route': 'normal', 'correctness': 'passed',
                'config': {'B': 32, 'M': 32, 'H': 3584, 'num_topk': 8, 'num_experts': 384, 'dtype': 'fp8', 'fp8_scale_dtype': 'int32'},
                'route_sha256': rcp.EXPECTED_ROUTE_SHA,
                'perf_enabled': True, 'warmup': 10, 'num_iters': 100, 'perf_tail': 50,
                'dispatch': {'measurement': 'kernel_duration_us', 'kernel_samples': 1600, 'mean_kernel_us': 180.5, 'p50_kernel_us': 179.0},
            }],
        }
        ok, disp = rcp.validate_perf_report(rep, 10, 100, 50)
        self.assertTrue(ok)
        self.assertEqual(disp['mean_kernel_us'], 180.5)

    def test_validate_perf_report_rejects_wrong_samples_or_skipped(self):
        rep = {
            'status': 'completed', 'world_size': 32, 'case_count': 1, 'result_count': 1,
            'all_results_explicitly_passed': True, 'skip_check': True, 'skip_perf_test': False,
            'trace_ops': False, 'seed': 20261128,
            'results': [{
                'route': 'normal', 'correctness': 'skipped',
                'config': {'B': 32, 'M': 32, 'H': 3584, 'num_topk': 8, 'num_experts': 384, 'dtype': 'fp8', 'fp8_scale_dtype': 'int32'},
                'route_sha256': rcp.EXPECTED_ROUTE_SHA,
                'perf_enabled': True, 'warmup': 10, 'num_iters': 100, 'perf_tail': 50,
                'dispatch': {'measurement': 'kernel_duration_us', 'kernel_samples': 1600, 'mean_kernel_us': 180.5},
            }],
        }
        ok, _ = rcp.validate_perf_report(rep, 10, 100, 50)
        self.assertFalse(ok)

    def test_compute_delta(self):
        d = rcp.compute_delta({'mean_kernel_us': 160.0, 'p50_kernel_us': 150.0}, {'mean_kernel_us': 200.0, 'p50_kernel_us': 200.0})
        self.assertEqual(d['mean_kernel_us']['delta_us'], -40.0)
        self.assertEqual(d['mean_kernel_us']['delta_pct'], -20.0)
        self.assertEqual(d['mean_kernel_us']['speedup_x'], 1.25)


if __name__ == '__main__':
    unittest.main()
