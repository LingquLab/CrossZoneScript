"""核验模型/cleanup边界及60轮原样本合并，不需要NPU或远程主机。"""
import copy
import hashlib
import json
from pathlib import Path
import statistics
import tempfile
import unittest
from unittest.mock import patch

import e192_full_records as full


class FullRecordsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.original_root=full.RESULT_ROOT
        full.RESULT_ROOT=Path(self.temp.name)
        self.root=full.RESULT_ROOT/'ep32-e192-perf-full-mte-A1-0123456789'
        self.root.mkdir()
        self.window=dict(control_dir=str(self.root),backend='native',trial='A1',transport='mte')
        self.write(self.root/'summary.json',dict(status='PASS',world_size=32,candidate=full.CANDIDATE,
            worker_sha256=full.FULL_WORKER_SHA,backend='native',trial='A1',transport='mte'))
        for node in range(4):
            self.write(self.root/f'node{node}-result.json',dict(status='PASS',exit_code=0,cleanup_confirmed=True,
                ranks_verified=8,cases_verified=2,occupancy_after={str(i):'idle' for i in range(8)}))
        for rank in range(32):
            for timer in (0,1):
                self.write(self.path(rank,timer),dict(rank=rank,world_size=32,candidate=full.CANDIDATE,
                    correctness='PASS',num_experts=192,experts_per_rank=6,model_variant='e192',
                    case=dict(mode='full',tokens=32,num_experts=192),timer=timer,allocation_capacity=1024,
                    clock_align=1,align_mode='at-first',validation_control='hccl',torch_process_group_initialized=True,
                    output_sha256=f'{rank:064x}',measurement=dict(timing='fixture-stream-event',warmups=10,measured=30,timer=bool(timer),samples=[
                        dict(iteration=i+1,duration_us=1.0 if i<29 else 1000.0) for i in range(30)])))
    def tearDown(self):
        full.RESULT_ROOT=self.original_root
        self.temp.cleanup()
    @staticmethod
    def write(path,value):
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text(json.dumps(value),encoding='utf-8')
    def path(self,rank,timer):
        return self.root/f'node{rank//8}'/f'full-bs0032-t{timer}'/f'rank{rank:04d}_benchmark.json'
    def test_raw_sixty_sample_merge_preserves_original_and_quantile(self):
        records,_=full.load_window_records(self.window,[32])
        second=copy.deepcopy(records)
        for row in second.values():
            for sample in row['measurement']['samples']:sample['duration_us']=100.0
        before=copy.deepcopy(records)
        merged=full.merge_rank_measurements(records,second,32,0)
        self.assertEqual(len(merged),32)
        values=[s['duration_us'] for s in merged[0]['samples']]
        self.assertEqual(len(values),60)
        self.assertEqual(merged[0]['measured'],60)
        self.assertEqual(statistics.median(values),100.0)
        self.assertNotEqual(statistics.median(values),(1.0+100.0)/2)
        self.assertEqual([s['iteration'] for s in merged[0]['samples']],list(range(1,61)))
        self.assertEqual(records,before)
        self.assertEqual(second[(0,32,0)]['measurement']['samples'][0]['iteration'],1)
    def test_wrong_model_and_unconfirmed_cleanup_rejected(self):
        path=self.path(0,0);row=json.loads(path.read_text());row['num_experts']=384;self.write(path,row)
        with self.assertRaises(AssertionError):full.load_window_records(self.window,[32])
        row['num_experts']=192;self.write(path,row)
        path=self.root/'node0-result.json';node=json.loads(path.read_text());node['cleanup_confirmed']=False;self.write(path,node)
        with self.assertRaises(AssertionError):full.load_window_records(self.window,[32])
    def test_output_changes_fingerprint_and_duplicate_records_rejected(self):
        _,fingerprint=full.load_window_records(self.window,[32])
        row=json.loads(self.path(0,0).read_text());row['output_sha256']='f'*64;self.write(self.path(0,0),row)
        _,changed=full.load_window_records(self.window,[32]);self.assertNotEqual(changed,fingerprint)
        self.write(self.root/'node0/duplicate/rank0000_benchmark.json',row)
        with self.assertRaises(AssertionError):full.load_window_records(self.window,[32])
    def test_missing_alignment_requires_exact_worker_contract_without_mutating_record(self):
        source="def tilexr_worker():\n worker=SimpleNamespace(align_mode='at-first')\n"
        row=dict(clock_align=True,clock_alignment=[dict(control_backend='tilexr-bootstrap',reference_cycle=1,release_cycle=2,error_bound_cycles=0)])
        before=copy.deepcopy(row)
        with self.assertRaises(AssertionError):full.verify_alignment(row,'tilexr')
        with self.assertRaises(AssertionError):full.verify_alignment(row,'native',source)
        with patch.object(full,'FULL_WORKER_SHA',hashlib.sha256(source.encode()).hexdigest()):
            full.verify_alignment(row,'tilexr',source)
            with self.assertRaises(AssertionError):full.verify_alignment(row,'tilexr',source+'\n')
            wrong=dict(row,align_mode='every')
            with self.assertRaises(AssertionError):full.verify_alignment(wrong,'tilexr',source)
        self.assertEqual(row,before)
    def test_clock_control_and_release_evidence_are_required(self):
        row=dict(clock_align=True,align_mode='at-first',clock_alignment=[dict(control_backend='tilexr-bootstrap',reference_cycle=10,release_cycle=11,error_bound_cycles=0)])
        full.verify_alignment(row,'tilexr')
        for key,value in [('control_backend','gloo'),('reference_cycle',0),('release_cycle',9),('error_bound_cycles',-1)]:
            wrong=copy.deepcopy(row);wrong['clock_alignment'][0][key]=value
            with self.subTest(key=key),self.assertRaises(AssertionError):full.verify_alignment(wrong,'tilexr')


if __name__=='__main__':unittest.main()
