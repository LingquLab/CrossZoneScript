"""验证四组映射、失败后继续独立组、状态不明时停止以及禁止重复执行。"""
import contextlib
import io
import json
from pathlib import Path
import runpy
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import weekly93_business_pairs_remote as batch


def passed(hosts):
    return dict(status='passed', hosts=hosts, tests_started=True, npu_tests_run=True,
        ranks_reported=16, ranks_passed=16, cleanup_completed=16, rank_stages=['completed'],
        all_16_devices_idle_after=True, measured_pair_samples=64,
        context=dict(ep=16, total_bs=64, hidden=5120, experts=96, topk=6, warmup=1,
                     iterations=2, profiler_enabled=True), cann_root='/home/c00996840/pkg/cann-9.3.0')


class WeeklyBusinessPairsTest(unittest.TestCase):
    def test_four_disjoint_pairs_match_controller_selection(self):
        found = []
        for label, hosts in batch.PAIRS:
            state = runpy.run_path(str(Path(__file__).with_name('dispatch_ep64_remote.py')),
                init_globals=dict(WEEKLY93_MODE=True, BUSINESS_TWO_HOSTS=True, BUSINESS_PAIR=label))
            self.assertEqual(state['HOSTS'], hosts)
            self.assertEqual(state['WORLD'], 16)
            self.assertFalse(state['COLLECTIVE_ONLY'])
            found.extend(hosts)
        self.assertEqual(len(set(found)), 8)
        self.assertTrue(all(host.startswith('141.61.54.') for host in found))

    def test_incomplete_cleanup_cannot_pass(self):
        hosts = batch.PAIRS[0][1]
        row = passed(hosts)
        row['cleanup_completed'] = 15
        self.assertEqual(batch.summarize_pair('12', hosts, row, 0)['status'], 'failed')

    def test_nonzero_controller_exit_cannot_pass(self):
        hosts = batch.PAIRS[0][1]
        self.assertEqual(batch.summarize_pair('12', hosts, passed(hosts), 1)['status'], 'failed')

    def test_busy_is_reported_as_not_run(self):
        hosts = batch.PAIRS[0][1]
        row = dict(status='failed', hosts=hosts, tests_started=False,
                   reason='devices_busy_or_unknown_no_test_started')
        self.assertEqual(batch.summarize_pair('12', hosts, row, 1)['outcome'], 'not_run_busy_or_unknown')

    def run_batch(self, folder, side_effect, retry=False):
        root = Path(folder)
        (root / 'run/scripts').mkdir(parents=True, exist_ok=True)
        with patch.object(batch, 'ROOT', root), patch.object(batch, 'PAIR_SOURCE', '', create=True), \
             patch.object(batch, 'RETRY_UNSTARTED_PAIRS', retry, create=True), \
             patch('subprocess.run', side_effect=side_effect) as run, contextlib.redirect_stdout(io.StringIO()) as output:
            code = batch.main()
        return code, json.loads(output.getvalue()), run

    def retry_evidence(self, folder):
        logs = Path(folder) / 'run/scripts'
        logs.mkdir(parents=True)
        prior = dict(status='failed', pairs_completed=4, log_dir='original-batch', pairs=[])
        checked = dict(status='passed', all_pairs_workers_never_started=True,
                       original_batch_log_dir='original-batch', hosts=[])
        for label, hosts in batch.PAIRS:
            run_id = 'original-pair-' + label
            prior['pairs'].append(dict(pair=label, hosts=hosts, run_id=run_id, npu_tests_run=False))
            checked['hosts'].extend(dict(pair=label, host=host, run_id=run_id, torchrun_started=False,
                ranks_reported=0, live_owned_pids=[], process_identity_unknown=[], forced_kill=False) for host in hosts)
        (logs / 'weekly93-four-pair-business-result.json').write_text(json.dumps(prior))
        (logs / 'weekly93-four-pair-business-inspection-result.json').write_text(json.dumps(checked))
        return logs, checked

    def test_retry_requires_inspected_unstarted_pairs_and_preserves_original(self):
        with tempfile.TemporaryDirectory() as folder:
            logs, _ = self.retry_evidence(folder)
            original = (logs / 'weekly93-four-pair-business-result.json').read_bytes()
            children = [SimpleNamespace(returncode=0, stdout=json.dumps(passed(hosts)).encode()) for _, hosts in batch.PAIRS]
            code, report, run = self.run_batch(folder, children, retry=True)
            self.assertEqual(code, 0)
            self.assertTrue(report['all_four_pairs_passed'])
            self.assertEqual((logs / 'weekly93-four-pair-business-result.json').read_bytes(), original)
            self.assertTrue(all(call.kwargs['input'].startswith(b'RETRY_UNSTARTED_PAIRS=True\n') for call in run.call_args_list))
            code, _, run = self.run_batch(folder, [], retry=True)
            self.assertEqual(code, 1)
            run.assert_not_called()

    def test_retry_rejects_unknown_prior_effects(self):
        with tempfile.TemporaryDirectory() as folder:
            logs, checked = self.retry_evidence(folder)
            checked['hosts'][0]['torchrun_started'] = True
            (logs / 'weekly93-four-pair-business-inspection-result.json').write_text(json.dumps(checked))
            code, _, run = self.run_batch(folder, [], retry=True)
            self.assertEqual(code, 1)
            run.assert_not_called()

    def test_terminal_failure_does_not_skip_independent_pairs(self):
        children = []
        for index, (_, hosts) in enumerate(batch.PAIRS):
            row = passed(hosts)
            if index == 0:
                row.update(status='failed', ranks_passed=0, cleanup_completed=0)
            children.append(SimpleNamespace(returncode=1 if index == 0 else 0, stdout=json.dumps(row).encode()))
        with tempfile.TemporaryDirectory() as folder:
            code, report, run = self.run_batch(folder, children)
        self.assertEqual(code, 1)
        self.assertEqual(run.call_count, 4)
        self.assertEqual(report['pairs_completed'], 4)
        self.assertEqual(report['pairs_passed'], 3)

    def test_all_four_pairs_must_complete_to_report_success(self):
        children = [SimpleNamespace(returncode=0, stdout=json.dumps(passed(hosts)).encode())
                    for _, hosts in batch.PAIRS]
        with tempfile.TemporaryDirectory() as folder:
            code, report, run = self.run_batch(folder, children)
        self.assertEqual(code, 0)
        self.assertEqual(run.call_count, 4)
        self.assertTrue(report['all_four_pairs_passed'])
        self.assertEqual(report['pairs_passed'], 4)

    def test_unknown_controller_completion_stops_new_launches(self):
        with tempfile.TemporaryDirectory() as folder:
            code, report, run = self.run_batch(folder, subprocess.TimeoutExpired('controller', 1200))
        self.assertEqual(code, 1)
        self.assertEqual(run.call_count, 1)
        self.assertTrue(report['controller_completion_unconfirmed'])
        self.assertEqual(report['pairs_completed'], 0)

    def test_existing_batch_receipt_is_not_replayed_or_overwritten(self):
        with tempfile.TemporaryDirectory() as folder:
            receipt = Path(folder) / 'run/scripts/weekly93-four-pair-business-result.json'
            receipt.parent.mkdir(parents=True)
            receipt.write_text('original-receipt')
            code, report, run = self.run_batch(folder, [])
            self.assertEqual(receipt.read_text(), 'original-receipt')
        self.assertEqual(code, 1)
        run.assert_not_called()
        self.assertEqual(report['reason'], 'batch_receipt_exists_no_replay')


if __name__ == '__main__':
    unittest.main()
