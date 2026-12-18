"""CPU 回归：轮转寻址、完整 EP16 配对记录和 AEEA/既有 ABBA 结果导出。"""
import contextlib
import copy
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / 'pod2_32')]
import abba_pushonly as exporter
import rotate_aeea1218 as experiment
from rotate_aeea_common1218 import KERNEL_SHA, target_rows
from rotate_aeea_fixture1218 import sources
from sparse_fixture1217 import sources as sparse_sources


def common_module(files):
    module = types.ModuleType('test_paired_common')
    exec(compile(files['abba_pushonly_common.py'], 'abba_pushonly_common.py', 'exec'), module.__dict__)
    return module


def samples(common, rank):
    candidate = common.PATTERN[1]
    identity = dict(rank=rank, pid=100 + rank, native_revision=common.PIN, product_head=common.PRODUCT_HEAD,
        pointers_before={'buffer': 4096}, pointers_after={'buffer': 4096},
        payload_sha256_before='payload', payload_sha256_after='payload',
        binary_before=dict(entry='fixed-kernel', sha256=KERNEL_SHA, bytes=4096),
        binary_after=dict(entry='fixed-kernel', sha256=KERNEL_SHA, bytes=4096),
        metadata_rank_bits_equal=True, metadata_valid_rows=1536,
        metadata_sha256={'A': 'a', candidate: 'candidate'}, native_hint_token_major=True,
        kernel_hashes_verified=True, combine_route_stride=2, combine_routed_rows=3072,
        combine_bank_rows=3328, extension_sha256='extension')
    records = []
    for spec in common.schedule('perf'):
        checked = spec['block'] == 0
        row = dict(spec, rank=rank, pid=identity['pid'], abba=True, aeea=candidate == 'E',
            pattern=common.PATTERN, push_only=True, sentinel=True, urma=False, world_size=16, tokens=256,
            workspace_stable=True, binary_stable=True, jit_entry='fixed-kernel', profiled=False,
            output_checked=False, tail_restore_checked=False,
            duration_us=(10 if spec['mode'] == 'A' else 15) + rank,
            alignment=dict(reference_cycle=1000 + spec['round'], release_cycle=2000 + spec['round'], error_bound_cycles=1),
            payload_checked=checked, holes_checked=checked and spec['mode'] == candidate)
        if checked:
            row.update(mismatch=0, nan=0, reduced_output_untouched=True, holes_untouched=True)
        records.append(row)
    return records, identity


class RotateAeeaTests(unittest.TestCase):
    def test_rotated_slots_and_stream_addresses(self):
        for token in range(256):
            rows = {target_rows(token, slot, 'E') for slot in range(6)}
            self.assertEqual(rows, set(range(12 * token, 12 * token + 12, 2)))
        # token 1 的物理 slot 0 存逻辑 s5，slot 1 存逻辑 s0。
        self.assertEqual(target_rows(1, 5, 'E'), 12)
        self.assertEqual(target_rows(1, 0, 'E'), 14)
        for sender in range(16):
            routes = [(token, slot) for token in range(256) for slot in range(6) if (token * 6 + slot) % 16 == sender]
            self.assertEqual(len(routes), 96)
            for mode, expected_count in [('A', 12), ('E', 8)]:
                lows = {(target_rows(t, s, mode) * 10240) & 0xffff for t, s in routes}
                self.assertEqual(len(lows), expected_count)
        for mode in 'AE':
            bank = [None] * 3328
            for sender in range(16):
                for token in range(256):
                    for slot in range(6):
                        if (token * 6 + slot) % 16 != sender:
                            continue
                        row = target_rows(token, slot, mode)
                        self.assertIsNone(bank[row])
                        bank[row] = (sender, token, slot)
            for token in range(256):
                for slot in range(6):
                    self.assertEqual(bank[target_rows(token, slot, mode)], ((token * 6 + slot) % 16, token, slot))
            self.assertTrue(all(value is None for value in bank[3072:]))
            if mode == 'E':
                self.assertTrue(all(value is None for value in bank[1:3072:2]))

    def test_schedule_summary_and_rejection(self):
        common = common_module(sources())
        pairs = {rank: samples(common, rank) for rank in range(16)}
        records = {rank: pair[0] for rank, pair in pairs.items()}
        identities = {rank: pair[1] for rank, pair in pairs.items()}
        result = common.summarize(records, identities, 'perf')
        self.assertEqual(result['pattern'], 'AEEA')
        self.assertEqual(result['paired_blocks'], 30)
        self.assertEqual(result['blocks_e_slower'], 30)
        self.assertEqual(result['paired_delta_us']['p50'], 5)
        self.assertEqual(result['modes']['A']['n'], 60)
        self.assertEqual(result['modes']['E']['n'], 60)
        self.assertTrue(all(row['n'] == 30 for banks in result['by_bank'].values() for row in banks.values()))
        for change in ('schedule', 'payload', 'holes'):
            bad = copy.deepcopy(records[0])
            if change == 'schedule':
                bad[1]['mode'] = 'B'
            elif change == 'payload':
                bad[1]['mismatch'] = 1
            else:
                bad[1]['holes_untouched'] = False
            with self.subTest(change=change), self.assertRaises(AssertionError):
                common.validate_records(bad, identities[0], 'perf')

    def test_export_aeea_and_legacy_abba(self):
        for files in (sources(), sparse_sources()):
            common = common_module(files)
            candidate = common.PATTERN[1]
            with self.subTest(pattern=common.PATTERN), tempfile.TemporaryDirectory() as temporary:
                output = Path(temporary)
                saved = dict(nodes=[58, 59], completed=[dict(case='test-case', phase='perf', revision=common.PIN, ranks=16)])

                def collect():
                    args = json.loads(Path(sys.argv[2]).read_text())
                    raw = Path(args['output_dir'])
                    (raw / 'meta').mkdir(parents=True)
                    plan = dict(revisions={'tokenmajor': common.PIN}, product_head=common.PRODUCT_HEAD,
                        world_size=16, bs=256, hidden=5120, topk=6,
                        generated={'abba_pushonly_bench.py': hashlib.sha256(files['abba_pushonly_bench.py'].encode()).hexdigest()})
                    (raw / 'meta/benchmark-plan.json').write_text(json.dumps(plan))
                    for rank in range(16):
                        folder = raw / 'cases/test-case' / f'node{rank // 8}'
                        folder.mkdir(parents=True, exist_ok=True)
                        records, identity = samples(common, rank)
                        (folder / f'rank{rank:02d}.json').write_text(json.dumps(records))
                        (folder / f'rank{rank:02d}-abba-identity.json').write_text(json.dumps(identity))
                        offset = dict(rank=rank, world_size=16, rank_offset_bytes=1024, local_offset_bytes=rank * 1024,
                            peer_window_offsets_bytes=[peer * 1024 for peer in range(16)],
                            relative_peer_offset_deltas_bytes=[(peer - rank) * 1024 for peer in range(16)],
                            workspace_bytes=593496064, extra_window_bytes=15 * 1024,
                            checked_window_bytes=593496064 + 15 * 1024,
                            comm_initializer='TileXRCommInitRankWithSharedQpDomain', memory_only_domain=False,
                            combine_urma=False, mailbox_mapping_verified=True, underlying_allocation_unchanged=True)
                        (folder / f'rank{rank:02d}-rank-offset.json').write_text(json.dumps(offset))
                    return 0

                with patch.multiple(exporter, OUTPUT=output, PIN=common.PIN, PRODUCT_HEAD=common.PRODUCT_HEAD,
                        PINS={'tokenmajor': common.PIN}, TARGETS=exporter.TARGETS, SUBDIR=exporter.SUBDIR,
                        collect=types.SimpleNamespace(main=collect), summarize=common.summarize), contextlib.redirect_stdout(io.StringIO()):
                    if candidate == 'E':
                        with patch.object(experiment, 'OUTPUT', output), patch.object(experiment.collector, 'main', collect):
                            experiment.export(saved, {'extension_sha256': 'extension'})
                            compile(experiment.collector.EXPORTER_SOURCE, '<node-export>', 'exec')
                    else:
                        exporter.export(saved, 'perf')
                result = json.loads((output / 'perf-summary.json').read_text())
                self.assertEqual(set(result['modes']), {'A', candidate})
                self.assertEqual(set(result['per_rank'][0]), {'rank', 'A', candidate})
                self.assertEqual(result['paired_delta_us']['p50'], 5)
                self.assertIn(f'Paired block {candidate}-A', (output / 'REPORT.md').read_text())

    def test_driver_programs_parse_without_remote_execution(self):
        programs = []

        def relay(command, source=None, **kwargs):
            import shlex
            program = source if source is not None else shlex.split(command)[2]
            compile(program, '<relay>', 'exec')
            programs.append(program)
            return 0, [dict(controller_running=False, completed=[])]

        with tempfile.TemporaryDirectory() as temporary, patch.object(experiment, 'OUTPUT', Path(temporary)), patch.object(experiment.driver, 'relay', relay):
            experiment.status()
            experiment.prepare()
        self.assertEqual(len(programs), 2)
        self.assertIn('pod3rotate1218', programs[1])


if __name__ == '__main__':
    unittest.main()
