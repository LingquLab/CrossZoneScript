"""只用于固定候选full采样的统计参数对照，不修改kernel或精度阈值。"""
import hashlib

BASE_WORKER_SHA='bd90ee2726ef89a03720dd96750786df8573554ef2c034ec2ac526bca3606ac4'


def install(timing_class, policy):
    if policy not in ('none','retained'):
        raise ValueError('statistics policy must be none or retained')
    original_raw=timing_class.raw_full
    original_collect=timing_class.collect

    def raw(self, output, stats, urma, *, timer=None, phase=None, before=None):
        if stats is not None:
            self._diagnostic_retained_stats=stats
        elif getattr(self,'_diagnostic_collect_active',False):
            storage=getattr(self,'_diagnostic_retained_stats',None)
            if storage is None:
                raise RuntimeError('diagnostic requires existing correctness/capture stats storage')
            if self._diagnostic_null_calls==0:
                self._diagnostic_active_storage=storage
                self._diagnostic_stats_before=storage.cpu().clone()
            self._diagnostic_null_calls+=1
            if policy=='retained':stats=storage
        return original_raw(self,output,stats,urma,timer=timer,phase=phase,before=before)

    def collect(self,index,reference):
        import torch
        e=self.config[0];rank=self.domain.group.rank();world=self.domain.group.size()
        routes=self.domain.slice_inputs(self.domain.handle)[2][:self.tokens].cpu().flatten()
        counts=torch.bincount(routes,minlength=e).to(torch.int32)
        self.domain.control.all_reduce(counts)
        local_counts=counts[rank*(e//world):(rank+1)*(e//world)]
        self._diagnostic_null_calls=0;self._diagnostic_collect_active=True
        try:
            result=original_collect(self,index,reference)
        finally:self._diagnostic_collect_active=False
        measurement=result['measurement'];calls=measurement['warmups']+measurement['measured']
        assert self._diagnostic_null_calls==calls==40
        after=self._diagnostic_active_storage.cpu()
        delta=after-self._diagnostic_stats_before
        expected=local_counts*calls if policy=='retained' else torch.zeros_like(local_counts)
        torch.testing.assert_close(delta,expected,rtol=0,atol=0)
        result['diagnostic_stats']=dict(policy=policy,measurement_kernel_calls=calls,delta_verified=True,
            reused_existing_storage=True,new_measurement_stats_allocations=0,
            scope='runtime optional pointer; stored tensor retained in both policies')
        return result

    timing_class.raw_full=raw
    timing_class.collect=collect


def inject_worker(base, module_source):
    assert hashlib.sha256(base.encode('utf-8')).hexdigest()==BASE_WORKER_SHA
    marker='    from megamoe_tilexr_dispatch import test'
    assert base.count(marker)==1
    setup=(marker+'\n    from megamoe_tilexr_timing import TileXRTiming\n'
        '    diagnostic={}\n    exec(compile('+repr(module_source)+',"statistics-diagnostic","exec"),diagnostic)\n'
        '    diagnostic["install"](TileXRTiming,args.diagnostic_stats)')
    worker=base.replace(marker,setup)
    marker="    parser.add_argument('--dispatch-urma-write'"
    assert worker.count(marker)==1
    worker=worker.replace(marker,"    parser.add_argument('--diagnostic-stats',choices=['none','retained'],default='none',help='统计指针对照：none保留原采样行为，retained复用既有tensor；默认none')\n"+marker)
    compile(worker,'full-statistics-worker','exec')
    return worker
