"""Validate per-receiver quiet anchors and summarize URMA bandwidth from the saved final-round trace."""


def analyze_quiet25(events):
    spans={(int(e['pid']),int(e['tid'])):e for e in events
           if e.get('ph')=='X' and e['name']=='quiet_wait'}
    points={(int(e['pid']),int(e['tid']),e['name']):e for e in events if e.get('ph')=='i'}
    senders={(rank,core) for rank in range(16) for core in range(24)}
    receivers={(rank,core) for rank in range(16) for core in range(24,56)}
    assert set(spans)==senders|receivers
    receiver_waits=[]
    for rank,core in receivers:
        complete=points[rank,core,'Receiver self copy complete']['ts']
        anchor=points[rank,core,'Receiver quiet anchor']['ts']
        poll=points[rank,core,'Flag polling begin']['ts']
        wait=spans[rank,core];end=wait['ts']+wait['dur']
        assert complete<=anchor<=wait['ts']<=end<=poll+0.000001
        assert end-anchor>=24.9,'receiver polled before its own 25us deadline'
        receiver_waits.append(end-anchor)
    assert sum(key[2]=='Quiet anchor published' for key in points)==16
    assert sum(key[2]=='Receiver quiet anchor' for key in points)==512
    bandwidth=[];total=0
    for rank in range(16):
        dbs=[e for e in events if e.get('ph')=='X' and e['name']=='urma_doorbell' and int(e['pid'])==rank]
        assert {int(e['tid']) for e in dbs}==set(range(24)) and len(dbs)==24
        size=sum(int(e['args']['token']) for e in dbs)*3808
        end=max(points[rank,core,'URMA CQ reclaim end']['ts'] for core in range(24))
        elapsed=end-min(e['ts'] for e in dbs);assert elapsed>0
        bandwidth.append(size/elapsed/1000);total+=size
    def distribution(values):return dict(min=min(values),median=statistics.median(values),max=max(values))
    return dict(quiet_spans=len(spans),receiver_anchor_count=512,sender_anchor_count=16,
                receiver_anchor_to_quiet_end_us=distribution(receiver_waits),
                receiver_local_output_before_anchor_verified=True,receiver_remote_poll_after_deadline_verified=True,
                rank_urma_GB_per_s=distribution(bandwidth),total_urma_bytes=total,
                bandwidth_scope='final-round per-rank first URMA doorbell to last URMA CQ reclaim end; 3808B per WQE')
