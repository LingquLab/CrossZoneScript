"""使用指定的真实stream-event sampler验证60轮合并契约；纯CPU。"""
import argparse
import copy
import hashlib
import importlib.util
from pathlib import Path
import unittest

from e192_full_records import summarize_merged_rank_samples

MEASURE=None


class RealSamplerTests(unittest.TestCase):
    def setUp(self):
        if MEASURE is None:self.skipTest('脚本方式显式传入--measure-source以验证真实sampler')
        self.first={};self.second={}
        for rank in range(32):
            a=dict(timing=MEASURE.TIMING,warmups=10,measured=30,timer=False,samples=[
                dict(iteration=i+1,duration_us=1.0+rank/1000 if i<29 else 1000.0) for i in range(30)])
            b=copy.deepcopy(a)
            for sample in b['samples']:sample['duration_us']=100.0
            self.first[(rank,32,0)]=dict(measurement=a);self.second[(rank,32,0)]=dict(measurement=b)
    def test_real_sampler_accepts_sixty_rounds_and_recomputes_quantile_without_mutation(self):
        originals=copy.deepcopy((self.first,self.second))
        result=summarize_merged_rank_samples(MEASURE,self.first,self.second,32,0)
        self.assertEqual(result['measured'],60)
        self.assertEqual(result['slowest_rank_us']['count'],60)
        self.assertEqual(result['all_rank_duration_us']['count'],1920)
        self.assertEqual(result['slowest_rank_us']['p50'],100.0)
        self.assertNotEqual(result['slowest_rank_us']['p50'],(1.031+100)/2)
        self.assertEqual((self.first,self.second),originals)
    def test_invalid_source_rounds_are_rejected_before_renumbering(self):
        self.first[(0,32,0)]['measurement']['samples'][1]['iteration']=1
        with self.assertRaises(AssertionError):summarize_merged_rank_samples(MEASURE,self.first,self.second,32,0)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--measure-source',type=Path,required=True,help='实际megamoe_tilexr_measure.py；不复制实现、不导入Torch/NPU。')
    args,rest=p.parse_known_args()
    source=args.measure_source.resolve();spec=importlib.util.spec_from_file_location('actual_megamoe_measure',source)
    MEASURE=importlib.util.module_from_spec(spec);spec.loader.exec_module(MEASURE)
    print('actual_sampler_sha256='+hashlib.sha256(source.read_bytes()).hexdigest(),flush=True)
    unittest.main(argv=[__file__,*rest])
