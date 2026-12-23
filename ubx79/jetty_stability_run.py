import json,subprocess,sys
from pathlib import Path
from datetime import datetime
from shared_jetty48_abcabc_wqe16_run import SSH,STAGE
common=Path(__file__).with_name('jetty_completion_concurrency_server.py').read_text()
common=common.replace("if __name__=='__main__': main()","")
specific=Path(__file__).with_name('jetty_stability_server.py').read_text()
src=(common+'\n'+specific).encode()
compile(src,'stability','exec')
p=subprocess.run(SSH+['root@90.90.93.79','python3 -B -'],input=src,capture_output=True,timeout=100)
log=STAGE/('jetty-stability-'+datetime.now().strftime('%Y%m%dT%H%M%S')+'.log')
log.write_bytes(p.stdout+p.stderr)
if p.returncode:
    sys.stderr.write(p.stderr[-2000:].decode(errors='replace'))
    raise SystemExit(p.returncode)
result=json.loads(p.stdout)
assert result['read_only'] and len(result['cases'])==4 and len(p.stdout)<180000
# 完整结果留在绿区日志，消息只导出每卡摘要和最常拖尾的五条 lane。
for case in result['cases']:
    case['system']['top_last_finishers']=case['system']['top_last_finishers'][:5]
    for rank in case['per_rank']:
        latency=rank['own_doorbell_latency_order']
        rank['own_doorbell_latency_order']={k:latency[k] for k in ('adjacent_spearman_mean','half_to_half_spearman','adjacent_slowest_quarter_overlap_mean')}

        st=rank['completion_order']
        last=st.pop('last_counts')
        means=st.pop('mean_completion_rank')
        counts=st.pop('slowest_quarter_counts')
        by_last=sorted(range(48),key=lambda i:last[i],reverse=True)[:3]
        st['most_frequent_last']=[dict(jetty=i,count=last[i],mean_rank=means[i],slow_quarter_count=counts[i]) for i in by_last if last[i]>0]
        st['slowest_mean_details']=[dict(jetty=i,mean_rank=means[i],last_count=last[i],slow_quarter_count=counts[i]) for i in st['slowest_by_mean_rank'][:3]]
result['full_green_log']=str(log)
result['export_omissions']+=['full per-lane arrays are saved in full_green_log']
text=json.dumps(result,separators=(',',':'))
assert len(text.encode())<22000, 'Compact result too large'
print(text)
