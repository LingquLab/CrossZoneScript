"""CPU 回归：F 地址特征、四模式 bank/时间均衡、同进程配对及结果导出。"""
import ast
import contextlib
import copy
import hashlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / 'pod2_32')]
import abef1218 as experiment
import abef_common1218 as common
import abba_pushonly as exporter
from abef_fixture1218 import sources
from rotate_aeea_fixture1218 import sources as aeea_sources


def samples(rank):
    identity = dict(rank=rank, pid=100 + rank, native_revision=common.PIN, product_head=common.PRODUCT_HEAD,
        pointers_before={'buffer': 4096}, pointers_after={'buffer': 4096},
        payload_sha256_before='payload', payload_sha256_after='payload',
        binary_before=dict(entry='fixed-kernel', sha256=common.KERNEL_SHA, bytes=4096),
        binary_after=dict(entry='fixed-kernel', sha256=common.KERNEL_SHA, bytes=4096),
        metadata_rank_bits_equal=True, metadata_valid_rows=1536,
        metadata_sha256={mode: mode for mode in common.MODES}, native_hint_token_major=True,
        kernel_hashes_verified=True, combine_route_stride=2, combine_routed_rows=3072,
        combine_bank_rows=3328, extension_sha256='extension')
    records = []
    for spec in common.schedule('perf'):
        checked = spec['block'] == 0
        row = dict(spec, rank=rank, pid=identity['pid'], abba=True, abef=True,
            pattern=common.PATTERN, push_only=True, sentinel=True, urma=False, world_size=16, tokens=256,
            workspace_stable=True, binary_stable=True, jit_entry='fixed-kernel', profiled=False,
            output_checked=False, tail_restore_checked=False,
            duration_us={'A': 10, 'B': 16, 'E': 11, 'F': 13}[spec['mode']] + rank,
            alignment=dict(reference_cycle=1000 + spec['round'], release_cycle=2000 + spec['round'], error_bound_cycles=1),
            payload_checked=checked, holes_checked=checked and spec['mode'] != 'A')
        if checked:
            row.update(mismatch=0, nan=0, reduced_output_untouched=True, holes_untouched=True)
        records.append(row)
    return records, identity


class AbefTests(unittest.TestCase):
    def test_address_mapping_and_four_aiv_relationship(self):
        for mode in common.MODES:
            bank = [None] * 3328
            for token in range(256):
                rows = []
                for slot in range(6):
                    row = common.target_rows(token, slot, mode)
                    self.assertIsNone(bank[row])
                    bank[row] = (token, slot)
                    rows.append(row)
                if mode != 'A':
                    self.assertEqual(set(rows), set(range(12 * token, 12 * token + 12, 2)))
            for token in range(256):
                for slot in range(6):
                    self.assertEqual(bank[common.target_rows(token, slot, mode)], (token, slot))
            self.assertTrue(all(value is None for value in bank[3072:]))
            if mode != 'A':
                self.assertTrue(all(value is None for value in bank[1:3072:2]))
        for sender in range(16):
            lane_steps = {}
            for mode, count in [('B', 1), ('E', 8), ('F', 8)]:
                for lane in range(4):
                    addresses = []
                    for expert in range(24):
                        token, slot = divmod(sender + expert * 16 + lane * 384, 6)
                        addresses.append(common.target_rows(token, slot, mode) * 10240)
                    self.assertEqual(len({address & 65535 for address in addresses}), count)
                    lane_steps[mode, lane] = {b - a for a, b in zip(addresses, addresses[1:])}
                for expert in range(24):
                    lows = set()
                    for lane in range(4):
                        token, slot = divmod(sender + expert * 16 + lane * 384, 6)
                        lows.add(common.target_rows(token, slot, mode) * 10240 & 65535)
                    self.assertEqual(len(lows), 3 if mode == 'E' else 1)
            for lane in range(4):
                self.assertEqual(lane_steps['E', lane], lane_steps['F', lane])
        self.assertEqual(common.target_rows(64, 0, 'E'), 776)
        self.assertEqual(common.target_rows(64, 0, 'F'), 768)

    def test_schedule_and_all_pairwise_statistics(self):
        pairs = {rank: samples(rank) for rank in range(16)}
        result = common.summarize({r: p[0] for r, p in pairs.items()}, {r: p[1] for r, p in pairs.items()}, 'perf')
        self.assertEqual(result['aligned_launches'], 320)
        self.assertEqual(result['paired_blocks'], 30)
        for mode, maximum in [('A', 25), ('B', 31), ('E', 26), ('F', 28)]:
            self.assertEqual(result['modes'][mode]['n'], 60)
            self.assertEqual(result['modes'][mode]['p50'], maximum)
            self.assertEqual([row['n'] for row in result['by_bank'][mode].values()], [30, 30])
            positions = [i for i, value in enumerate(common.PATTERN) if value == mode]
            self.assertEqual(sum(positions), 7)
        for name, delta in [('E-B', -5), ('F-E', 2), ('F-B', -3)]:
            self.assertEqual(result['pairwise'][name]['delta_us']['p50'], delta)

    def test_invalid_records_are_rejected(self):
        records, identity = samples(0)
        for change in ('bank', 'holes', 'metadata', 'binary', 'source'):
            bad, proof = copy.deepcopy(records), copy.deepcopy(identity)
            if change == 'bank':
                bad[3]['bank'] = 0
            elif change == 'holes':
                bad[3]['holes_untouched'] = False
            elif change == 'metadata':
                del proof['metadata_sha256']['F']
            elif change == 'binary':
                proof['binary_before']['sha256'] = proof['binary_after']['sha256'] = '0' * 64
            else:
                proof['payload_sha256_after'] = 'changed'
            with self.subTest(change=change), self.assertRaises(AssertionError):
                common.validate_records(bad, proof, 'perf')

    def test_generated_worker_keeps_the_timed_launch(self):
        def timed(source):
            return next(ast.dump(node, include_attributes=False) for node in ast.walk(ast.parse(source))
                if isinstance(node, ast.With) and any(isinstance(item.context_expr, ast.Call)
                    and isinstance(item.context_expr.func, ast.Attribute) and item.context_expr.func.attr == 'launch'
                    for item in node.items))
        files = sources()
        for name, text in files.items():
            compile(text, name, 'exec')
        self.assertEqual(timed(files['abba_pushonly_bench.py']), timed(aeea_sources()['abba_pushonly_bench.py']))

    def test_driver_exports_all_modes_and_pairs(self):
        files = sources()
        with tempfile.TemporaryDirectory() as temporary:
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
                    records, identity = samples(rank)
                    (folder / f'rank{rank:02d}.json').write_text(json.dumps(records))
                    (folder / f'rank{rank:02d}-abba-identity.json').write_text(json.dumps(identity))
                    offset = dict(rank=rank, world_size=16, rank_offset_bytes=1024, local_offset_bytes=rank * 1024,
                        peer_window_offsets_bytes=[p * 1024 for p in range(16)],
                        relative_peer_offset_deltas_bytes=[(p - rank) * 1024 for p in range(16)],
                        workspace_bytes=593496064, extra_window_bytes=15 * 1024,
                        checked_window_bytes=593496064 + 15 * 1024,
                        comm_initializer='TileXRCommInitRankWithSharedQpDomain', memory_only_domain=False,
                        combine_urma=False, mailbox_mapping_verified=True, underlying_allocation_unchanged=True)
                    (folder / f'rank{rank:02d}-rank-offset.json').write_text(json.dumps(offset))
                return 0

            with patch.multiple(exporter, OUTPUT=output, PIN=exporter.PIN, PRODUCT_HEAD=exporter.PRODUCT_HEAD,
                    PINS=exporter.PINS, TARGETS=exporter.TARGETS, SUBDIR=exporter.SUBDIR,
                    collect=exporter.collect, summarize=exporter.summarize), patch.object(experiment, 'OUTPUT', output), \
                    patch.object(experiment.collector, 'main', collect), contextlib.redirect_stdout(io.StringIO()):
                experiment.export(saved, {'extension_sha256': 'extension'})
                compile(experiment.collector.EXPORTER_SOURCE, '<node-export>', 'exec')
            result = json.loads((output / 'perf-summary.json').read_text())
            self.assertEqual(set(result['per_rank'][0]), {'rank', 'A', 'B', 'E', 'F'})
            self.assertEqual(result['warmup_payload_rank_checks'], 128)
            self.assertEqual(result['warmup_hole_rank_checks'], 96)
            self.assertEqual(result['target_rows'], common.FORMULAS)
            self.assertEqual(set(result['pairwise']), {'E-B', 'F-E', 'F-B'})
            report = (output / 'REPORT.md').read_text()
            self.assertIn('8 launches A/B/E/F/F/E/B/A', report)
            self.assertIn('Paired block F-E', report)


if __name__ == '__main__':
    unittest.main()
