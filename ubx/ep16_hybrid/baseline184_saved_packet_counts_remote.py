"""Correlate one-BB, 4096-byte baseline WRITE counts with MAC size buckets; excess alone is not proof of retries."""
import json
from pathlib import Path
import re

CASE=Path('/root/ubx-ep16-urma-ccfe74629aad/bs512-full-rdma31.5-5')
before_path=CASE/'nic-before-dispatch.json';after_path=CASE/'nic-after-dispatch.json'
before=json.loads(before_path.read_text());after=json.loads(after_path.read_text())
tx=[0]*8;rx=[0]*8;timed_out=[0]*8
for rank in range(16):
    data=json.loads((CASE/f'rank{rank}/round0-queues.json').read_text())
    assert len(data['rows'])==24
    for values in data['rows']:
        queue=dict(zip(data['columns'],values));worker=queue['worker']
        count=queue['producer'] # First round: no wrap, one 64-byte WQEBB per single-SGE WRITE.
        assert 0<count<=64
        peer_index=worker%6;destination=rank^((peer_index//2+1)*4+2+peer_index%2)
        tx[rank//2]+=count;rx[destination//2]+=count
        if queue['error']==4:timed_out[rank//2]+=count
rows=[]
for index in range(8):
    nic='hrn5_'+str(index);old=before[nic]['values'];new=after[nic]['values']
    assert before[nic]['netdev']==after[nic]['netdev']
    def delta(name):return new[name]-old[name] if name in new and name in old else None
    sent=delta('mac_tx_4096_8191_oct_pkt_num');received=delta('mac_rx_4096_8191_oct_pkt_num')
    netdev=before[nic]['netdev'];mtu=Path('/sys/class/net')/netdev/'mtu'
    row={'nic':nic,'netdev':netdev,'current_mtu':int(mtu.read_text()) if mtu.exists() else None,
         'posted_write_wqes':tx[index],'expected_incoming_wqes':rx[index],'software_timeout_wqes':timed_out[index],
         'tx_4k_bucket':sent,'rx_4k_bucket':received,
         'tx_65_127_bucket':delta('mac_tx_65_127_oct_pkt_num'),'rx_65_127_bucket':delta('mac_rx_65_127_oct_pkt_num'),
         'tx_total_packets':delta('mac_tx_total_pkt_num'),'rx_total_packets':delta('mac_rx_total_pkt_num')}
    if sent is not None:
        row['tx_4k_minus_posted_wqes']=sent-tx[index]
        row['tx_excess_minus_timeout_wqes']=sent-tx[index]-timed_out[index]
    rows.append(row)
names=sorted({key for row in before.values() for key in row['values'] if re.search(r'retry|retrans|roce|rnr|nack|nak',key,re.I)})
summary={'saved_only':True,'npu_work_launched':False,'evidence':str(CASE),
         'counter_window_seconds':round(after_path.stat().st_mtime-before_path.stat().st_mtime,3),
         'posted_write_wqes':sum(tx),'expected_incoming_wqes':sum(rx),'software_timeout_wqes':sum(timed_out),
         'nics':rows,'retry_related_counter_names':names[:24],'retry_related_counter_count':len(names),
         'scope':'MAC size buckets include all traffic in the window; this comparison alone cannot prove retransmission'}
(CASE/'wqe-packet-count-comparison.json').write_text(json.dumps(summary))
print(json.dumps(summary,separators=(',',':')))
