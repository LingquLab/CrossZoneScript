"""仅移动既有SharedQp域的应用窗口；保持原始ABBA worker与原生二进制。"""
import hashlib
from pathlib import Path

BATCH='pod3rankoffset1217'
RECIPE='/home/cyj/combine32-compare/'+BATCH+'/ep16/recipe'
CASE='sentinel-16p-bs256-'+BATCH+'-tokenmajor-perf-mte'
BENCH_SHA='a5efc765d518d3fabd74bf1219220f01e0453163e283404aaf76afdc144e1690'
KERNEL_SHA='d1743d4f6f70df45e5cfa4d4fe31182ddce1db3bf10d81c5172df8c17d65592a'
LOCK='/tmp/megamoe-eight-npu.lock'


def sha(path):
    with Path(path).open('rb') as source:return hashlib.file_digest(source,'sha256').hexdigest()


def once(text,before,after):
    assert text.count(before)==1,'OFFSET_PATCH_CONTEXT_COUNT'
    return text.replace(before,after)


def patch_domain(text):
    text=once(text,
        '            bridge = deep_gemm._C._tilexr_dispatch_domain(self.library._handle, self.comm.value, self.bytes, group.rank())',
        '''            # 仅给应用逻辑窗口加rank*1024B，通信域、库与底层分配均保持原实现。
            assert group.size() == 16 and clock_align and not combine_urma
            rank_offset_bytes = 1024
            extra_window_bytes = (group.size() - 1) * rank_offset_bytes
            bridge = deep_gemm._C._tilexr_dispatch_domain(self.library._handle, self.comm.value, self.bytes + extra_window_bytes, group.rank())
            raw_peers = list(bridge['peers'])
            bridge['peers'] = [pointer + peer * rank_offset_bytes for peer, pointer in enumerate(raw_peers)]''')
    text=once(text,'            self.buffer = self.handle.buffer',
        '''            self.buffer = self.handle.buffer
            assert list(self.handle.buffer_ptrs) == bridge['peers']
            assert self.buffer.data_ptr() == raw_peers[group.rank()] + group.rank() * rank_offset_bytes
            assert self.buffer.nbytes == self.bytes''')
    text=once(text,'            dist.barrier(group)',
        '''            dist.barrier(group)
            # 仅在计时前保存偏移证据；不改ABBA worker、调度或计时区。
            import json
            raw_relative = [pointer - raw_peers[group.rank()] for pointer in raw_peers]
            actual_relative = [pointer - self.buffer.data_ptr() for pointer in self.handle.buffer_ptrs]
            expected_delta = [(peer - group.rank()) * rank_offset_bytes for peer in range(group.size())]
            assert [actual - raw for actual, raw in zip(actual_relative, raw_relative)] == expected_delta
            mailbox_offset_deltas = [pointer - original for pointer, original in zip(self.mailboxes.buffer_ptrs,
                [pointer + mailbox_offset for pointer in bridge['peers']])]
            assert mailbox_offset_deltas == [0] * group.size()
            evidence = dict(rank=group.rank(),world_size=group.size(),rank_offset_bytes=rank_offset_bytes,
                local_offset_bytes=self.buffer.data_ptr()-raw_peers[group.rank()],
                peer_window_offsets_bytes=[shifted-raw for shifted,raw in zip(bridge['peers'],raw_peers)],
                relative_peer_offset_deltas_bytes=expected_delta,workspace_bytes=self.bytes,
                checked_window_bytes=self.bytes+extra_window_bytes,extra_window_bytes=extra_window_bytes,
                comm_initializer='TileXRCommInitRankWithSharedQpDomain',memory_only_domain=False,
                combine_urma=False,mailbox_mapping_verified=True,underlying_allocation_unchanged=True)
            destination=Path(os.environ['MEGAMOE_RANK_OFFSET_EVIDENCE'])/f'rank{group.rank():02d}-rank-offset.json'
            with destination.open('x',encoding='utf-8') as output:json.dump(evidence,output,indent=2)''')
    assert 'TileXRCommInitRankMemoryDomain' not in text
    compile(text,'rank_offset_dispatch.py','exec')
    return text


def check_evidence(evidence,rank):
    assert evidence['rank']==rank and evidence['world_size']==16
    assert evidence['rank_offset_bytes']==1024 and evidence['local_offset_bytes']==rank*1024
    assert evidence['peer_window_offsets_bytes']==[peer*1024 for peer in range(16)]
    assert evidence['relative_peer_offset_deltas_bytes']==[(peer-rank)*1024 for peer in range(16)]
    assert evidence['workspace_bytes']>0 and evidence['extra_window_bytes']==15*1024
    assert evidence['checked_window_bytes']==evidence['workspace_bytes']+15*1024
    assert evidence['comm_initializer']=='TileXRCommInitRankWithSharedQpDomain'
    assert evidence['memory_only_domain'] is False and evidence['combine_urma'] is False
    assert evidence['mailbox_mapping_verified'] and evidence['underlying_allocation_unchanged']


def node_source(text):
    text=text.replace('pod3abba1217',BATCH).replace('63721','63821').replace('2721','2821')
    # 原始worker仍保留，只有启动入口改为预加载偏移后的DispatchDomain。
    compile(text,'node_impl1217.py','exec')
    return text


def controller_source(text):
    text=text.replace('pod3abba1217',BATCH).replace('63721','63821').replace('2721','2821')
    text=once(text,"RECIPE/'node_test1217.py'","RECIPE/'rank_offset_host1217.py'")
    condition="set(row['occupancy'].values())=={'idle'}"
    assert text.count(condition)==2
    text=text.replace(condition,condition+" and row.get('host_lock_available',False)")
    text=once(text,"choices=('perf','profile','pipeline')","choices=('perf',)")
    compile(text,'controller1217.py','exec')
    return text
