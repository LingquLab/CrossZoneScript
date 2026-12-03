"""Generate an offline AllGather report from a completed, validated native run."""
import csv,hashlib,html,json,math,re
from pathlib import Path

def create_report(receipt,hccl,desktop_directory=None):
    assert receipt['status']=='PASS' and receipt['validated_ranks']==16
    root=Path(receipt['result_directory']);parameters=receipt['parameters']
    rounds=parameters['rounds'];launches=parameters['launches'];jettys=7+parameters['die0']+parameters['die1']
    assert receipt['validation_rounds_per_rank']==rounds*launches
    records=[]
    for rank in range(16):
        text=(root/('rank-'+str(rank)+'.stdout')).read_text(errors='replace')
        items=[]
        for line in text.splitlines():
            if not line.startswith('JETTY_TIMING '):continue
            fields=dict(re.findall(r'(\w+)=([^\s]+)',line))
            if not all(k in fields for k in ('iteration','jetty','start_cycle','end_cycle','elapsed_cycles')):continue
            item={key:int(fields[key]) for key in ('iteration','jetty','start_cycle','end_cycle','elapsed_cycles')}
            item['rank']=rank
            assert 0<=item['jetty']<jettys and 0<=item['iteration']<rounds*launches
            assert item['elapsed_cycles']>0 and item['end_cycle']-item['start_cycle']==item['elapsed_cycles']
            items.append(item)
        assert len(items)==jettys*rounds*launches,'Incomplete saved Jetty timing records; repair offline without rerunning NPU'
        assert len({(x['iteration'],x['jetty']) for x in items})==len(items)
        records.extend(items)
    metric={key:receipt[key] for key in ('input_bytes_per_rank','output_bytes_per_rank','nonself_bytes_per_rank','effective_per_rank_GBps','kernel_internal_ms_per_round','kernel_internal_ms_per_launch','timing_scope')}
    metric.update(operation='Multi-Jetty AllGather',ranks=16,rounds_per_launch=rounds,launches=launches,wqe_bytes=parameters['wqe_bytes'],repeat=parameters['repeat'],receiver_rotation_wqes=parameters['rotation'],jetty_samples=len(records),target_effective_per_rank_GBps=hccl['effective_per_rank_GBps'],meets_target=receipt['effective_per_rank_GBps']>=hccl['effective_per_rank_GBps'])
    assert math.isfinite(metric['effective_per_rank_GBps']) and metric['effective_per_rank_GBps']>0
    (root/'performance.json').write_text(json.dumps(metric,ensure_ascii=False,indent=2),encoding='utf-8')
    with (root/'performance.csv').open('w',newline='',encoding='utf-8-sig') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(metric));writer.writeheader();writer.writerow(metric)
    with (root/'jetty_timings.csv').open('w',newline='',encoding='utf-8-sig') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(records[0]));writer.writeheader();writer.writerows(records)
    # Relative origins are selected per rank and iteration. Different card clocks
    # are never presented as one globally aligned timeline.
    compact=[[x[k] for k in ('rank','iteration','jetty','start_cycle','end_cycle','elapsed_cycles')] for x in records]
    headings='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>Multi-Jetty AllGather</title>
<style>body{font:15px system-ui;margin:32px;max-width:1250px;color:#17212c}table{border-collapse:collapse;width:100%;margin:20px 0}th,td{border-bottom:1px solid #ddd;padding:10px;text-align:left}select{padding:6px;margin:8px}svg{width:100%;height:auto}pre{white-space:pre-wrap;background:#f4f6f8;padding:16px}small{color:#536170}</style>
<h1>Multi-Jetty AllGather</h1>'''
    def row(values):return '<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in values)+'</tr>'
    table='<table><tr><th>测试</th><th>输入 MiB/rank</th><th>输出 MiB/rank</th><th>每次耗时 ms</th><th>有效带宽 GB/s/rank</th></tr>'
    table+=row(['HCCL AICPU AllToAll',f"{hccl['input_bytes_per_rank']/1048576:.6f}",f"{hccl['input_bytes_per_rank']/1048576:.6f}",f"{hccl['average_device_us']/1000:.6f}",f"{hccl['effective_per_rank_GBps']:.6f}"])
    table+=row(['Multi-Jetty AllGather',f"{metric['input_bytes_per_rank']/1048576:.6f}",f"{metric['output_bytes_per_rank']/1048576:.6f}",f"{metric['kernel_internal_ms_per_round']:.6f}",f"{metric['effective_per_rank_GBps']:.6f}"])
    table+='</table><p>两项均按非自身数据量计算有效带宽。AllGather 使用设备计数器，包含传输前同步、通信和自身拷贝，排除每轮数据准备与校验。HCCL 使用 20 次调用的 ACL Event 区间，可能包含 Host 下发间隙。</p>'
    controls='<h2>Jetty 时间线</h2><p>同一 rank 内相对时间；不同 rank 不做全局时钟对齐。周期到微秒的换算沿用原生 benchmark。</p><label>Rank <select id="rank"></select></label><label>Round <select id="round"></select></label><svg id="timeline" viewBox="0 0 1100 660"></svg>'
    data=json.dumps(compact,separators=(',',':'))
    script='''<script>const records=DATA, rankSelect=document.getElementById('rank'),roundSelect=document.getElementById('round');
for(let n=0;n<16;n++)rankSelect.add(new Option(n,n));for(let n=0;n<ROUNDS;n++)roundSelect.add(new Option(n,n));
const svg=document.getElementById('timeline'),ns='http://www.w3.org/2000/svg';
function node(tag,attrs,text){const e=document.createElementNS(ns,tag);for(const[k,v]of Object.entries(attrs))e.setAttribute(k,v);if(text!==undefined)e.textContent=text;svg.append(e);return e;}
function render(){svg.replaceChildren();const rows=records.filter(x=>x[0]===+rankSelect.value&&x[1]===+roundSelect.value).sort((a,b)=>a[2]-b[2]);const origin=Math.min(...rows.map(x=>x[3])),end=Math.max(...rows.map(x=>x[4])),span=Math.max(1,end-origin);node('text',{x:160,y:20},'0 µs');node('text',{x:960,y:20},(span/1000).toFixed(3)+' µs');rows.forEach((r,index)=>{const y=45+index*29,j=r[2],color=j<7?'#78909c':j<11?'#2979b8':'#dd8c28';node('text',{x:5,y:y+17},'Jetty '+j+' '+(j<7?'Fullmesh':j<11?'die0':'die1'));const bar=node('rect',{x:160+850*(r[3]-origin)/span,y,width:Math.max(1,850*r[5]/span),height:21,fill:color,rx:3});const title=document.createElementNS(ns,'title');title.textContent=(r[5]/1000).toFixed(3)+' µs';bar.append(title);});}
rankSelect.onchange=render;roundSelect.onchange=render;render();</script>'''.replace('DATA',data).replace('ROUNDS',str(rounds*launches))
    content=headings+table+controls+'<h2>测试参数</h2><pre>'+html.escape(json.dumps(metric,ensure_ascii=False,indent=2))+'</pre>'+script+'</html>'
    target=root/'visualization.html';target.write_text(content,encoding='utf-8')
    desktop=Path(desktop_directory or 'C:/Users/l00654177/Desktop/拓扑信息')/('allgather-'+parameters['run_id']+'.html')
    desktop.write_bytes(target.read_bytes())
    return {'performance_json':str(root/'performance.json'),'performance_csv':str(root/'performance.csv'),'jetty_csv':str(root/'jetty_timings.csv'),'visualization':str(desktop),'visualization_sha256':hashlib.sha256(target.read_bytes()).hexdigest(),'jetty_samples':len(records),'meets_target':metric['meets_target']}
