"""Offline unit tests for ep32_perf finish-on-runtime-foreign policy (no SSH, no NPU)."""
import ast
import io
import json
import pathlib
import sys
import tempfile
import threading
import time
import unittest

ROOT = pathlib.Path(__file__).resolve().parent
SHARED = ROOT.parent / 'ep32_guard_baseline'
sys.path.insert(0, str(ROOT))
import run_candidate_perf as rcp
import guard_finish_on_foreign as gff
import coordinator_finish_on_foreign as cff
import build_o1o5_candidate as boc
import run_o1_vs_o1o5_perf as rpaired
import build_multi_candidates as bmc
import run_o1_vs_candidates_perf as rmat


def _make_pipe_stdin():
    r_fd, w_fd = __import__('os').pipe()
    return open(r_fd, 'r', encoding='utf-8', buffering=1), open(w_fd, 'w', encoding='utf-8', buffering=1)


def _send(w, obj):
    w.write(json.dumps(obj) + '\n')
    w.flush()


class Ep32PerfOfflineTests(unittest.TestCase):
    def test_all_python_files_compile(self):
        for p in sorted(ROOT.glob('*.py')):
            src = p.read_text(encoding='utf-8')
            compile(src, str(p), 'exec')
            ast.parse(src)

    def test_owned_session_ast_identical_to_audited_baseline(self):
        old_ast = ast.parse((SHARED / 'guard_before.py').read_text(encoding='utf-8'))
        new_ast = ast.parse((ROOT / 'guard_finish_on_foreign.py').read_text(encoding='utf-8'))
        a = next(n for n in old_ast.body if isinstance(n, ast.ClassDef) and n.name == 'OwnedSession')
        b = next(n for n in new_ast.body if isinstance(n, ast.ClassDef) and n.name == 'OwnedSession')
        self.assertEqual(ast.dump(a, include_attributes=False), ast.dump(b, include_attributes=False))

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

    def test_validate_perf_report_rejects_skipped_check(self):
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

    def test_compute_delta_marks_contended_warning(self):
        d_clean = rcp.compute_delta({'mean_kernel_us': 160.0}, {'mean_kernel_us': 200.0}, 'exclusive', 'exclusive')
        self.assertTrue(d_clean['comparable_exclusive'])
        self.assertIsNone(d_clean['warning'])
        self.assertEqual(d_clean['metrics']['mean_kernel_us']['delta_us'], -40.0)

        d_cont = rcp.compute_delta({'mean_kernel_us': 160.0}, {'mean_kernel_us': 200.0}, 'contended', 'exclusive')
        self.assertFalse(d_cont['comparable_exclusive'])
        self.assertEqual(d_cont['warning'], 'CONTENDED_NOT_EXCLUSIVE_COMPARABLE')

    def _run_guard_scenario(self, probe_fn, argv, extra_cfg=None, send_stop_after=None):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            ev_root = root / 'guard-ev'
            r_in, w_in = _make_pipe_stdin()
            out_buf = io.StringIO()
            cfg = {
                'argv': argv,
                'cwd': str(root),
                'environment': {},
                'nonce': 'testnonce123',
                'evidence_root': str(ev_root),
                'launch_ledger': str(root / 'launch-once.json'),
                'launcher_timeout': 10,
                'run_interval': 0.05,
                'probe_budget': 2,
                'heartbeat_timeout': 5,
                'term_grace': 1,
                'finish_on_runtime_foreign': True,
            }
            if extra_cfg:
                cfg.update(extra_cfg)
            guard = gff.Guard(cfg, stdin=r_in, stdout=out_buf, probe=probe_fn)
            result_box = {}

            def worker():
                result_box['res'] = guard.run()

            t = threading.Thread(target=worker)
            t.start()
            # Wait briefly for ready or unavailable
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and t.is_alive():
                lines = [json.loads(l) for l in out_buf.getvalue().splitlines() if l.strip()]
                if any(x.get('event') == 'ready' for x in lines):
                    _send(w_in, {'action': 'arm'})
                    break
                if any(x.get('event') == 'finished' for x in lines):
                    break
                time.sleep(0.02)
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline and t.is_alive():
                lines = [json.loads(l) for l in out_buf.getvalue().splitlines() if l.strip()]
                if any(x.get('event') == 'armed' for x in lines):
                    _send(w_in, {'action': 'launch'})
                    break
                if any(x.get('event') == 'finished' for x in lines):
                    break
                time.sleep(0.02)
            # Keep heartbeats flowing until guard finishes
            hb_start = time.monotonic()
            stopped_sent = False
            while t.is_alive() and time.monotonic() - hb_start < 8:
                try:
                    _send(w_in, {'action': 'heartbeat'})
                except OSError:
                    break
                if send_stop_after is not None and not stopped_sent and time.monotonic() - hb_start >= send_stop_after:
                    stopped_sent = True
                    _send(w_in, {'action': 'stop', 'reason': 'user_cancel'})
                time.sleep(0.05)
            w_in.close()
            t.join(timeout=5)
            r_in.close()
            events = [json.loads(l) for l in (ev_root / 'guard-events.jsonl').read_text().splitlines()]
            return result_box['res'], events

    def test_prelaunch_foreign_still_blocks_launch(self):
        def probe(owner, budget):
            return {'available': False, 'health_ok': True, 'reason': 'foreign_device_process', 'cards': [{'card': 0, 'foreign_pids': [99999], 'verified': True}]}

        res, _ = self._run_guard_scenario(probe, [sys.executable, '-c', 'print(1)'])
        self.assertEqual(res['status'], 'NOT_LAUNCHED_UNAVAILABLE')
        self.assertFalse(res['launcher_started'])

    def test_postlaunch_foreign_finishes_and_marks_contended(self):
        calls = {'n': 0}

        def probe(owner, budget):
            calls['n'] += 1
            if owner is None:
                return {'available': True, 'health_ok': True, 'reason': 'verified', 'cards': []}
            return {
                'available': False, 'health_ok': True, 'reason': 'foreign_device_process',
                'cards': [{'card': 0, 'foreign_pids': [88888], 'identity_unverifiable_pids': [], 'verified': True}],
            }

        res, events = self._run_guard_scenario(probe, [sys.executable, '-c', 'import time; time.sleep(0.25)'])
        self.assertEqual(res['status'], 'EXITED_CONTENDED')
        self.assertEqual(res['exit_code'], 0)
        self.assertTrue(res['cleanup_confirmed'])
        self.assertTrue(res['runtime_contended'])
        self.assertEqual(res['sample_quality'], 'contended')
        self.assertTrue(res['samples_acceptable'])
        self.assertFalse(res['exclusive_samples_acceptable'])
        self.assertGreaterEqual(res['contention_sample_count'], 1)
        self.assertTrue(any(e.get('event') == 'runtime_foreign_observed' and e.get('abort') is False for e in events))

    def test_postlaunch_health_fault_still_aborts_immediately(self):
        def probe(owner, budget):
            if owner is None:
                return {'available': True, 'health_ok': True, 'reason': 'verified', 'cards': []}
            return {
                'available': False, 'health_ok': False, 'reason': 'health_or_probe_unverifiable',
                'cards': [{'card': 0, 'foreign_pids': [], 'verified': False}],
            }

        res, _ = self._run_guard_scenario(probe, [sys.executable, '-c', 'import time; time.sleep(5)'])
        self.assertEqual(res['status'], 'INTERRUPTED_REJECT_SAMPLES')
        self.assertEqual(res['reason'], 'health_or_probe_unverifiable')
        self.assertTrue(res['cleanup_confirmed'])
        self.assertFalse(res['samples_acceptable'])

    def test_postlaunch_timeout_still_aborts(self):
        def probe(owner, budget):
            return {'available': True, 'health_ok': True, 'reason': 'verified', 'cards': []}

        res, _ = self._run_guard_scenario(
            probe, [sys.executable, '-c', 'import time; time.sleep(5)'],
            extra_cfg={'launcher_timeout': 0.2},
        )
        self.assertEqual(res['status'], 'INTERRUPTED_REJECT_SAMPLES')
        self.assertEqual(res['reason'], 'launcher_timeout')
        self.assertTrue(res['cleanup_confirmed'])

    def test_postlaunch_explicit_stop_still_aborts(self):
        def probe(owner, budget):
            return {'available': True, 'health_ok': True, 'reason': 'verified', 'cards': []}

        res, _ = self._run_guard_scenario(
            probe, [sys.executable, '-c', 'import time; time.sleep(5)'],
            send_stop_after=0.15,
        )
        self.assertEqual(res['status'], 'INTERRUPTED_REJECT_SAMPLES')
        self.assertIn('user_cancel', res['reason'])
        self.assertTrue(res['cleanup_confirmed'])

    def test_coordinator_allows_runtime_foreign_and_marks_contended(self):
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            agent = root / 'fake_agent.py'
            agent.write_text(
                'import sys, json, time\n'
                'cfg = json.loads(sys.stdin.readline())\n'
                'print(json.dumps({"event":"snapshot","available":True,"health_ok":True,"reason":"verified"}), flush=True)\n'
                'print(json.dumps({"event":"ready"}), flush=True)\n'
                'for line in sys.stdin:\n'
                '    cmd = json.loads(line)\n'
                '    if cmd["action"] == "arm":\n'
                '        print(json.dumps({"event":"armed"}), flush=True)\n'
                '    elif cmd["action"] == "launch":\n'
                '        print(json.dumps({"event":"started","root_identity":{"pid":1}}), flush=True)\n'
                '        print(json.dumps({"event":"snapshot","available":False,"health_ok":True,"reason":"foreign_device_process","foreign":[{"card":0,"pids":[77777]}]}), flush=True)\n'
                '        print(json.dumps({"event":"runtime_foreign_observed","abort":False}), flush=True)\n'
                '        time.sleep(0.1)\n'
                '        print(json.dumps({"event":"finished","result":{"status":"EXITED_CONTENDED","launcher_started":True,"exit_code":0,"cleanup_confirmed":True,"runtime_contended":True,"samples_acceptable":True,"exclusive_samples_acceptable":False}}), flush=True)\n'
                '        break\n'
                '    elif cmd["action"] == "stop":\n'
                '        print(json.dumps({"event":"finished","result":{"status":"INTERRUPTED_REJECT_SAMPLES","launcher_started":True,"exit_code":1,"cleanup_confirmed":True,"runtime_contended":False,"samples_acceptable":False}}), flush=True)\n'
                '        break\n',
                encoding='utf-8',
            )
            hosts = ['h1', 'h2']
            configs = {h: {'agent_python': sys.executable, 'finish_on_runtime_foreign': True} for h in hosts}
            agent_paths = {h: str(agent) for h in hosts}
            # Mock Peer Popen to run locally without ssh
            orig_popen = cff.subprocess.Popen

            def local_popen(cmd, **kwargs):
                return orig_popen([sys.executable, '-u', str(agent)], **kwargs)

            cff.subprocess.Popen = local_popen
            try:
                res = cff.run_attempt(['ssh'], hosts, agent_paths, configs, root / 'exec', timeout=15, stable_seconds=0.1)
            finally:
                cff.subprocess.Popen = orig_popen
            self.assertEqual(res['status'], 'PROCESS_EXECUTION_COMPLETE')
            self.assertTrue(res['process_execution_accepted'])
            self.assertTrue(res['runtime_contended'])
            self.assertEqual(res['sample_quality'], 'contended')
            self.assertFalse(res['exclusive_samples_acceptable'])
            self.assertEqual(res['contended_hosts'], ['h1', 'h2'])

    def test_validate_build_args_and_paired_args(self):
        rev = 'a' * 40
        bcfg = boc.validate_build_args({'revision': rev, 'ref': 'personal/l00826879-ubx-o1-o5'})
        self.assertEqual(bcfg['label'], 'o1o5')
        self.assertEqual(bcfg['expected_ancestor'], boc.DEFAULT_ANCESTOR)
        with self.assertRaises(AssertionError):
            boc.validate_build_args({'revision': 'short'})
        with self.assertRaises(AssertionError):
            boc.validate_build_args({'revision': rev, 'label': '807'})

        pcfg = rpaired.validate_paired_args({
            'candidate_build_marker': 'cann93-o1o5-1234567890ab-active.json',
            'candidate_revision': rev,
        })
        self.assertEqual(pcfg['order'], ['807', 'o1o5'])
        self.assertEqual(pcfg['poll_interval_seconds'], 300)
        with self.assertRaises(AssertionError):
            rpaired.validate_paired_args({'candidate_build_marker': '../escape.json', 'candidate_revision': rev})
        with self.assertRaises(AssertionError):
            rpaired.validate_paired_args({'candidate_build_marker': 'm.json', 'candidate_revision': rev, 'order': ['o1o5', 'o1o5']})

    def test_load_target_specs_verifies_sdk_parity_and_wheel_hashes(self):
        rev = 'b' * 40
        sdk_libs = {'liba.so': '1' * 64, 'libb.so': '2' * 64, 'libc.so': '3' * 64, 'libd.so': '4' * 64}
        with tempfile.TemporaryDirectory() as td:
            root = pathlib.Path(td)
            series = root / 'series'
            series.mkdir()
            opt_assets = root / 'opt'
            opt_assets.mkdir()
            o1_arch = series / 'o1-arch'
            o1_arch.mkdir()
            cand_arch = series / 'cand-arch'
            cand_arch.mkdir()

            o1_w = {'90.90.93.83': 'c' * 64, '90.90.93.86': 'd' * 64}
            cand_w = {'90.90.93.83': 'e' * 64, '90.90.93.86': 'f' * 64}
            (opt_assets / 'wheel_hashes.json').write_text(json.dumps({'807': o1_w}), encoding='utf-8')
            o1_rows = [
                {'host': h, 'result': {'status': 'ALL_THREE_FRESH_CANN93_CPU_PASS', 'protected_state_unchanged': True,
                                       'candidates': [{'label': '807', 'revision': rpaired.O1_REVISION, 'wheel_sha256': o1_w[h],
                                                       'status': 'FRESH_CANN93_NATIVE_RUNTIME_CPU_PASS', 'CPU': {'bundled_libraries': sdk_libs}}]}}
                for h in rpaired.HOSTS
            ]
            (o1_arch / 'full-build-results.json').write_text(json.dumps(o1_rows), encoding='utf-8')
            (series / 'cann93-native-opt-three-active.json').write_text(json.dumps({
                'status': 'CPU_BUILD_COMPLETE',
                'root': '/root/deepep-build-validation/cann93-native-opt-three-b60180fa95c0',
                'archive': str(o1_arch),
                'results': str(o1_arch / 'full-build-results.json'),
            }), encoding='utf-8')

            cand_rows = [
                {'host': h, 'result': {'status': 'SINGLE_CANDIDATE_FRESH_CANN93_CPU_PASS', 'protected_state_unchanged': True,
                                       'candidates': [{'label': 'o1o5', 'revision': rev, 'wheel_sha256': cand_w[h],
                                                       'status': 'FRESH_CANN93_NATIVE_RUNTIME_CPU_PASS', 'CPU': {'bundled_libraries': sdk_libs}}]}}
                for h in rpaired.HOSTS
            ]
            (cand_arch / 'full-build-results.json').write_text(json.dumps(cand_rows), encoding='utf-8')
            (series / 'cann93-o1o5-test-active.json').write_text(json.dumps({
                'status': 'CPU_BUILD_COMPLETE',
                'label': 'o1o5',
                'revision': rev,
                'root': '/root/deepep-build-validation/cann93-o1o5-test',
                'archive': str(cand_arch),
                'results': str(cand_arch / 'full-build-results.json'),
            }), encoding='utf-8')

            cfg = rpaired.validate_paired_args({
                'candidate_build_marker': 'cann93-o1o5-test-active.json',
                'candidate_revision': rev,
                'candidate_wheel_hashes': cand_w,
            })
            specs = rpaired._load_target_specs(series, opt_assets, cfg)
            self.assertTrue(specs['807']['reused_build_artifact'])
            self.assertFalse(specs['o1o5']['reused_build_artifact'])
            self.assertEqual(specs['o1o5']['wheel_hashes'], cand_w)

            # SDK mismatch must fail closed
            cand_rows[0]['result']['candidates'][0]['CPU']['bundled_libraries'] = {'liba.so': '9' * 64}
            (cand_arch / 'full-build-results.json').write_text(json.dumps(cand_rows), encoding='utf-8')
            with self.assertRaises(AssertionError):
                rpaired._load_target_specs(series, opt_assets, cfg)

    def test_multi_candidate_build_and_multi_shape_matrix_validation(self):
        r3, r4, rcq = '1' * 40, '2' * 40, '3' * 40
        mb = bmc.validate_multi_build_args({
            'candidates': [
                {'label': 'o3', 'revision': r3},
                {'label': 'o4', 'revision': r4},
                {'label': 'cq_tail', 'revision': rcq},
            ]
        })
        self.assertEqual([c['label'] for c in mb['candidates']], ['o3', 'o4', 'cq_tail'])
        with self.assertRaises(AssertionError):
            bmc.validate_multi_build_args({'candidates': [{'label': 'o3', 'revision': r3}, {'label': 'o3', 'revision': r4}]})

        mcfg = rmat.validate_matrix_args({
            'candidates': {
                'o3': {'build_marker': 'm-o3.json', 'revision': r3},
                'o4': {'build_marker': 'm-o4.json', 'revision': r4},
                'cq_tail': {'build_marker': 'm-cq.json', 'revision': rcq},
            },
            'plan': [
                {'label': '807', 'num_tokens': 32},
                {'label': 'o3', 'num_tokens': 32},
                {'label': 'o4', 'num_tokens': 32},
                {'label': 'cq_tail', 'num_tokens': 32},
                {'label': '807', 'num_tokens': 64},
                {'label': 'o4', 'num_tokens': 64},
                {'label': '807', 'num_tokens': 128},
                {'label': 'o4', 'num_tokens': 128},
            ],
        })
        self.assertEqual(len(mcfg['plan']), 8)
        self.assertEqual(mcfg['poll_interval_seconds'], 300)

        # Reject candidate shape without matching same-shape 807 control
        with self.assertRaises(AssertionError):
            rmat.validate_matrix_args({
                'candidates': {'o4': {'build_marker': 'm-o4.json', 'revision': r4}},
                'plan': [{'label': '807', 'num_tokens': 32}, {'label': 'o4', 'num_tokens': 64}],
            })

    def test_validate_perf_report_b64_and_same_shape_comparisons(self):
        sha64 = 'a' * 64
        rep64 = {
            'status': 'completed', 'world_size': 32, 'case_count': 1, 'result_count': 1,
            'all_results_explicitly_passed': True, 'skip_check': False, 'skip_perf_test': False,
            'trace_ops': False, 'seed': 20261128,
            'results': [{
                'route': 'normal', 'correctness': 'passed',
                'config': {'B': 64, 'M': 64, 'H': 3584, 'num_topk': 8, 'num_experts': 384, 'dtype': 'fp8', 'fp8_scale_dtype': 'int32'},
                'route_sha256': sha64,
                'perf_enabled': True, 'warmup': 10, 'num_iters': 100, 'perf_tail': 50,
                'dispatch': {'measurement': 'kernel_duration_us', 'kernel_samples': 1600, 'mean_kernel_us': 55.0},
            }],
        }
        ok, disp = rcp.validate_perf_report(rep64, 10, 100, 50, expected_num_tokens=64)
        self.assertTrue(ok)
        self.assertEqual(disp['mean_kernel_us'], 55.0)
        # M!=B must fail
        rep64['results'][0]['config']['M'] = 32
        ok_bad, _ = rcp.validate_perf_report(rep64, 10, 100, 50, expected_num_tokens=64)
        self.assertFalse(ok_bad)

        latest = {
            '807@B64': {'label': '807', 'num_tokens': 64, 'route_sha256': sha64, 'sample_quality': 'exclusive', 'dispatch_perf': {'mean_kernel_us': 60.0}},
            'o4@B64': {'label': 'o4', 'num_tokens': 64, 'route_sha256': sha64, 'sample_quality': 'exclusive', 'dispatch_perf': {'mean_kernel_us': 54.0}},
        }
        comps = rmat.compute_same_shape_comparisons(latest)
        self.assertTrue(comps['o4_vs_807@B64']['comparable_exclusive'])
        self.assertTrue(comps['o4_vs_807@B64']['route_sha256_match'])
        self.assertEqual(comps['o4_vs_807@B64']['metrics']['mean_kernel_us']['delta_pct'], -10.0)

        # Mismatched route_sha256 must disable comparable_exclusive
        latest['o4@B64']['route_sha256'] = 'b' * 64
        comps_bad = rmat.compute_same_shape_comparisons(latest)
        self.assertFalse(comps_bad['o4_vs_807@B64']['comparable_exclusive'])
        self.assertEqual(comps_bad['o4_vs_807@B64']['warning'], 'ROUTE_SHA256_MISMATCH')


if __name__ == '__main__':
    unittest.main()
