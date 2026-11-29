"""Run the original LL harness with an explicit UBX diagnostic record decoder."""
from deep_ep.utils.ll_reference_profile import ReferenceTrace

def complete(self):
    if self.launches!=1:raise RuntimeError('expected exactly one dispatch per diagnostic record')
    self.raw=self.tensor.cpu().tolist()
    records=[]
    scale=1e6/self.frequency_hz
    for core,rows in enumerate(self.raw):
        w=[v for row in rows for v in row]
        if w[51]!=core or w[53]!=len(self.raw) or w[59]!=0x4C4C4350 or w[61]!=1:
            raise RuntimeError('incomplete diagnostic core record')
        role='send' if core<len(self.raw)//2 else 'receive'
        values={'total':(w[21]-w[0])*scale}
        def interval(name,a,b):
            if b<a:raise RuntimeError('nonmonotonic '+name)
            values[name]=(b-a)*scale
        if role=='send':
            interval('entry',w[0],w[8]);interval('route_publish',w[8],w[112])
            interval('local_payload_fanout',w[112],w[113]);interval('remote_pair_pack_put',w[113],w[114])
            interval('rdma_quiet',w[114],w[9]);interval('tail',w[9],w[21])
            values['pair_scan_nested']=w[124]*scale
        else:
            interval('entry',w[0],w[10]);interval('route_acquire_count',w[10],w[11])
            interval('prefix_coordination',w[11],w[18]);interval('relay',w[18],w[115])
            interval('final_receive',w[115],w[19]);interval('tail',w[19],w[21])
            for name,index in [('relay_route_load_nested',120),('relay_pair_scan_nested',121),('relay_landing_wait_nested',122),('relay_deliver_nested',123),('receive_poll_nested',33),('receive_consume_nested',34)]:values[name]=w[index]*scale
            if core==len(self.raw)//2:
                interval('prefix_join_nested',w[11],w[12]);interval('prefix_build_nested',w[12],w[13])
        records.append({'core':core,'role':role,'rank':w[50],'stages_us':values})
    self.report={'format':'ubx-stage-diagnostics-v1','schema':4,'rank':w[50],'active_aiv':len(self.raw),'records':records,'interpretation':'same-core durations; sender and receiver overlap; nested counters overlap parent intervals; diagnostic build'}
ReferenceTrace.complete=complete
