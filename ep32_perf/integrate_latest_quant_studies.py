"""Read verified Windows study exports and integrate derived data only. No NPU/SSH/compile."""
import pathlib,json,csv,hashlib,math,datetime,uuid,html
BASE=pathlib.Path('D:/work/UBX攻关/new/int-test')
IDENTITIES={'mxfp8-input-buffer-study':'dbefa4a4a7e6633bd4d5f2914835f6f39968d8c7','int8-input-buffer-study':'a96c87288b36e4c393dca5cb61296f8ebbaf231f','mxfp8-prefetch-study':'e2ca9a5aace806ec6112fb0d0faee420cb4e7903','quant-only-1000-study':'d852d9c8bdca44f57d61de09c3ac62fa353209dd','syncfix-mte-only-study':'7ae35dddecbe16f21e26cb3d9691e086bb853fe8'}
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
 tracked={};sources=[];manifests={}
 def track(p):
  name=p.relative_to(BASE).as_posix();h=sha(p)
  if name in tracked:assert tracked[name]['sha256_before']==h
  else:tracked[name]={'path':name,'bytes':p.stat().st_size,'sha256_before':h}
  return p
 for name,identity in IDENTITIES.items():
  m=BASE/name/'export-manifest.json';track(m);obj=json.loads(m.read_text(encoding='utf-8'));actual=obj.get('sha',obj.get('measurement_sha'));assert actual==identity,(name,actual);manifests[name]=obj;sources.append({'study':name,'measurement_sha':identity,'export_manifest_sha256':sha(m),'report_directory':str(BASE/name)})
 def read(study,rel):
  p=track(BASE/study/rel);row=next((x for x in manifests[study]['files'] if x.get('path',x.get('relative_path'))==rel),None);assert row and row['sha256']==sha(p),'Source manifest mismatch '+str(p)
  with p.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
 primary=[]
 statsfields=['window_cycles_median','window_cycles_min','window_cycles_max','window_assumed_us_median','window_assumed_us_min','window_assumed_us_max','acl_total_init_included_us_median','acl_total_init_included_us_min','acl_total_init_included_us_max']
 for study,fmt,prefetch in [('mxfp8-input-buffer-study','mxfp8',False),('int8-input-buffer-study','int8_v0',False),('mxfp8-prefetch-study','mxfp8',True)]:
  rs=read(study,'cases.csv');assert len(rs)==(2 if prefetch else 4)
  for x in rs:
   n=int(float(x['input_buffers']));label=('MXFP8' if fmt=='mxfp8' else 'INT8 V0')+' / input'+str(n)+(' / prefetchV2' if prefetch else ' / 无显式预取')
   assert int(float(x['tokens']))==128 and int(float(x['wire_bytes']))==1048576
   row={'configuration':label,'format':fmt,'input_buffers':n,'prefetch':prefetch,'kind':x['kind'],'tokens':128,'wire_bytes_per_token':8192,'input_bytes_per_token':14336,'Smooth_bytes_per_token':28672 if fmt=='int8_v0' else 0,'measurement_sha':IDENTITIES[study],'study':study,'source_csv':study+'/cases.csv',**{k:float(x[k]) for k in statsfields}}
   assert abs(row['window_assumed_us_median']-row['window_cycles_median']/1000)<1e-8;primary.append(row)
 assert len(primary)==10
 groups=list(dict.fromkeys(x['configuration'] for x in primary));summary=[]
 for label in groups:
  a=next(x for x in primary if x['configuration']==label and x['kind']=='on');b=next(x for x in primary if x['configuration']==label and x['kind']=='off');delta=a['window_assumed_us_median']-b['window_assumed_us_median']
  summary.append({'configuration':label,'format':a['format'],'input_buffers':a['input_buffers'],'prefetch':a['prefetch'],'measurement_sha':a['measurement_sha'],'study':a['study'],'on_window_us':a['window_assumed_us_median'],'off_window_us':b['window_assumed_us_median'],'delta_us':delta,'delta_per_token_us':delta/128,'on_window_us_per_token':a['window_assumed_us_median']/128,'off_window_us_per_token':b['window_assumed_us_median']/128,'on_acl_us':a['acl_total_init_included_us_median'],'off_acl_us':b['acl_total_init_included_us_median'],'acl_delta_us':a['acl_total_init_included_us_median']-b['acl_total_init_included_us_median']})
 summary.sort(key=lambda x:(0 if x['format']=='mxfp8' else 1,x['input_buffers'],x['prefetch']))
 for study in ['mxfp8-input-buffer-study','int8-input-buffer-study']:
  rs=read(study,'comparison.csv')
  for x in rs:
   current=next(y for y in summary if y['study']==study and y['input_buffers']==int(float(x['input_buffers'])));assert abs(current['delta_us']-float(x['on_minus_off_us']))<1e-9
 pref=read('mxfp8-prefetch-study','on-off.csv');assert abs(next(x for x in summary if x['prefetch'])['delta_us']-float(pref[0]['prefetch_delta_us']))<1e-9
 def config(fmt,n,pref=False):return next(x for x in summary if x['format']==fmt and x['input_buffers']==n and x['prefetch']==pref)
 changes=[]
 for title,a,b in [('MX输入1→2',config('mxfp8',1),config('mxfp8',2)),('INT8输入1→2',config('int8_v0',1),config('int8_v0',2)),('MX双输入无预取→预取V2',config('mxfp8',2),config('mxfp8',2,True))]:
  for kind in ['on','off']:
   old=a[kind+'_window_us'];new=b[kind+'_window_us'];changes.append({'comparison':title,'kind':kind,'reference_sha':a['measurement_sha'],'new_sha':b['measurement_sha'],'reference_window_us':old,'new_window_us':new,'new_minus_reference_us':new-old,'new_over_reference_minus_one_percent':100*(new/old-1),'reference_acl_us':a[kind+'_acl_us'],'new_acl_us':b[kind+'_acl_us']})
 pure=read('quant-only-1000-study','raw-host-output.csv');assert len(pure)==2;micro=[]
 for x in pure:
  assert int(float(x['iterations']))==1000
  us=float(x['per_quant_assumed_us_median']);cycles=float(x['loop_cycles_median']);assert abs(us-cycles/1000000)<1e-9
  micro.append({'benchmark':'纯quant 1000次循环均摊','mode':x['mode'],'measurement_sha':IDENTITIES['quant-only-1000-study'],'device_scope':'single AIV / device8','iterations_or_tokens':1000,'raw_window_cycles_median':cycles,'per_operation_cycles':float(x['per_quant_cycles_median']),'per_operation_assumed_us':us,'fit_us_per_operation':'','fit_max_abs_residual_us':'','scope':'Includes algorithm synchronization/PIPE_V/loop; input and Smooth loaded once outside window; not same scope as transfer cases.'})
 mte=read('syncfix-mte-only-study','mte-only-cases.csv');assert len(mte)==4;xs=[float(x['tokens']) for x in mte];ys=[float(x['loop_cycles_median'])/1000 for x in mte];xm=math.fsum(xs)/4;ym=math.fsum(ys)/4;slope=math.fsum((x-xm)*(y-ym) for x,y in zip(xs,ys))/math.fsum((x-xm)**2 for x in xs);intercept=ym-slope*xm;maxres=max(abs(y-(intercept+slope*x)) for x,y in zip(xs,ys));q=next(x for x in mte if int(float(x['tokens']))==128)
 micro.append({'benchmark':'UB-ready纯MTE批量发送','mode':'immutable8192B UB','measurement_sha':IDENTITIES['syncfix-mte-only-study'],'device_scope':'single sender AIV /8→12','iterations_or_tokens':128,'raw_window_cycles_median':float(q['loop_cycles_median']),'per_operation_cycles':float(q['loop_cycles_median'])/128,'per_operation_assumed_us':float(q['per_send_assumed_us_median']),'fit_us_per_operation':slope,'fit_max_abs_residual_us':maxres,'scope':'No per-token MTE2/Vector pack/quant. Includes scalar issue/control, start gate, final drain. Bulk amortized service, not isolated DMA instruction latency.'})
 out=BASE/'quant-latest-summary'
 if out.exists():out=BASE/('quant-latest-summary-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6])
 out.mkdir();counts={}
 def savecsv(name,rows):
  with (out/name).open('w',encoding='utf-8-sig',newline='') as f:w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
  with (out/name).open(encoding='utf-8-sig',newline='') as f:counts[name]=len(list(csv.DictReader(f)))
  assert counts[name]==len(rows)
 for name,rows in [('latest-results.csv',primary),('latest-on-off.csv',summary),('configuration-changes.csv',changes),('microbenchmarks.csv',micro),('mte-microbenchmark-series.csv',mte),('measurement-sources.csv',sources)]:savecsv(name,rows)
 fmt=lambda x:format(x,'.10g') if isinstance(x,(int,float)) else str(x)
 def table(rows,cols):return '<div class="scroll"><table><thead><tr>'+''.join('<th>'+html.escape(label)+'</th>' for k,label in cols)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+html.escape(fmt(x[k]))+'</td>' for k,label in cols)+'</tr>' for x in rows)+'</tbody></table></div>'
 cols=[('configuration','配置'),('on_window_us','ON窗口µs'),('off_window_us','OFF窗口µs'),('delta_us','ON−OFF µs'),('delta_per_token_us','Δ/Token µs'),('on_acl_us','ON ACL µs'),('off_acl_us','OFF ACL µs'),('measurement_sha','测量SHA')]
 conclusions=['双输入Buffer显著改善OFF：MXFP8减少30.760962%，INT8减少46.380566%；它们仍包含MTE2+Vector pack+send，不是纯MTE3服务。','在线ON没有随双输入Buffer改善：MX103.875→103.8725µs；INT8本轮149.3425→150.019µs（+0.453%）。','MX显式预取V2未见窗口改善：ON103.8725→103.8935µs，OFF54.7525→54.768µs，变化均不到0.03%。它是双input Buffer、TQue深度1，不是深度2队列。','大ON/OFF差距仍存在：最新MX预取版49.1255µs（.383792969/token），INT8双输入95.269µs（.744289063/token）。这是在线量化与准备/依赖路径的增量，不计算精确隐藏率或据此断言无异步重叠。']
 methodology='主表均H7168、N128、physical8→12、单sender AIV、8发送槽、5warmup20samples、每token8192wire；Window从首input-ready后到最终MTE3_S drain，首token输入排除、后续输入计入；ACL整核另列。input on/off均14336B；INT8两路径另读Smooth28672B，MX不使用Smooth。SYS_CNT默认1GHz assumed_product_rule_1GHz，未校准。只保存Host聚合median/min/max，无逐sample时间戳。'
 scope='MX单/双输入只比较dbef两版MXFP8-only布局；INT8单/双输入只比较a96两版owned-input half布局。不能把旧allmode当当前单输入控制，也不能把MX/INT8差值当数学格式相同的纯quant成本。预取e2与旧dbef n2是跨时间独立进程参照，旧控制未重测，不作配对统计显著性结论。INT8显式预取尚未测，本汇总没有该项结果。'
 microscope='微基准口径独立：纯quant含内部同步、PIPE_V和1000次循环，输入/Smooth只加载一次；UB-ready MTE循环没有每token MTE2、Vector pack或quant，属于批量均摊服务。其4N拟合最大残差约'+fmt(maxres)+'µs，不是精确单次DMA latency。与主表不能直接叠加、相减或相除来计算隐藏比例；即使Δ/Token接近纯quant数字，也不足以证明0%或100%隐藏。'
 correctness='现有q/scales与transfer7680B逻辑payload验证通过；INT8另两次16边界row check通过。完整8192B已接收，但wire间隙/填充并未全部逐字节检查。所有实测已结束；本次仅离线整合派生CSV，没有NPU、编译、新采集或重新解析原Trace。'
 style='<style>body{font:15px system-ui,sans-serif;max-width:1600px;margin:28px auto;padding:0 20px;background:#f4f7fa;color:#19344d;line-height:1.7}section{background:white;padding:20px;border:1px solid #dce4ed;border-radius:10px;margin:18px 0}.scroll{overflow:auto}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}td,th{padding:8px;border-bottom:1px solid #dce4ed;text-align:right}.note{background:#fff1d7;border-left:5px solid #bc7d1b;padding:12px}a{color:#155fa6}</style>'
 links=''.join('<li><a href="../'+x['study']+'/先看对照.html">'+x['study']+' 原报告</a>：'+x['measurement_sha']+'</li>' for x in sources)
 page='<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>最新MXFP8与INT8量化传输实验汇总</title>'+style+'<h1>最新数据：输入Buffer与显式预取</h1><p>3个主比较测量身份、5种已测配置、10个ON/OFF case；另表保留2类独立微基准。</p><section><h2>当前结论</h2><ol>'+''.join('<li>'+x+'</li>' for x in conclusions)+'</ol></section><section><h2>最新主结果：设备窗口与ACL</h2>'+table(summary,cols)+'<p>单位µs，Window按1GHz假设换算。完整原cycles、min/median/max见<a href="latest-results.csv">10case CSV</a>；差分见<a href="latest-on-off.csv">5配置CSV</a>。</p></section><section><h2>配置变化</h2>'+table(changes,[('comparison','变化'),('kind','路径'),('reference_window_us','原窗口µs'),('new_window_us','新窗口µs'),('new_minus_reference_us','差µs'),('new_over_reference_minus_one_percent','变化%')])+'</section><section><h2>独立微基准：不可与主表混算</h2>'+table(micro,[('benchmark','微基准'),('mode','模式'),('per_operation_assumed_us','均摊µs/次'),('fit_us_per_operation','拟合µs/次'),('fit_max_abs_residual_us','拟合最大残差µs'),('measurement_sha','测量SHA')])+'<p class="note">'+microscope+'</p></section>'+''.join('<section><h2>'+title+'</h2><p>'+txt+'</p></section>' for title,txt in [('共同计时条件',methodology),('版本与比较范围',scope),('验证及本次操作',correctness)])+'<section><h2>文件与来源</h2><ul><li><a href="latest-results.csv">10case原cycles及窗口/ACL统计</a> · <a href="latest-on-off.csv">5配置ON/OFF</a> · <a href="configuration-changes.csv">6项变化</a></li><li><a href="microbenchmarks.csv">微基准独立表</a> · <a href="mte-microbenchmark-series.csv">MTE四N原聚合</a> · <a href="measurement-sources.csv">测量身份</a></li><li><a href="source-hash-manifest.json">输入hash</a> · <a href="integration-manifest.json">输出hash</a> · <a href="report.md">中文报告</a></li>'+links+'</ul></section></html>'
 (out/'先看汇总.html').write_text(page,encoding='utf-8')
 md=['# 最新量化与传输实验汇总','',*['- '+x for x in conclusions],'','|配置|ON窗口µs|OFF窗口µs|ON−OFFµs|Δ/Tokenµs|ON ACLµs|OFF ACLµs|测量SHA|','|---|---|---|---|---|---|---|---|']
 for x in summary:md.append('|'+ '|'.join(fmt(x[k]) for k,label in cols)+'|')
 md+=['','## 口径',methodology,'',scope,'','## 独立微基准',json.dumps(micro,ensure_ascii=False,indent=2),'',microscope,'','## 验证',correctness,'','所有源CSV逐项匹配已有导出manifest；分析前后输入hash不变。量化/传输算法源和生成码证据仍保留在各原报告目录，不重新采集或合并原Trace。']
 (out/'report.md').write_text('\n'.join(md),encoding='utf-8')
 for rel,x in tracked.items():x['sha256_after']=sha(BASE/rel);assert x['sha256_before']==x['sha256_after']
 (out/'source-hash-manifest.json').write_text(json.dumps({'inputs_unchanged':True,'files':list(tracked.values())},ensure_ascii=False,indent=2),encoding='utf-8')
 files=[p for p in out.iterdir() if p.is_file()];manifest={'generated_UTC':datetime.datetime.now(datetime.timezone.utc).isoformat(),'source_manifests_verified':True,'inputs_unchanged':True,'primary_cases':10,'configurations':5,'source_identities':IDENTITIES,'CSV_data_rows':counts,'no_npu_launch':True,'no_compile':True,'no_trace_reparse':True,'files':[{'path':p.name,'bytes':p.stat().st_size,'sha256':sha(p)} for p in sorted(files)]};(out/'integration-manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
 assert all(sha(out/x['path'])==x['sha256'] for x in manifest['files'])
 result={'status':'INTEGRATED_VERIFIED','directory':str(out),'reader':str(out/'先看汇总.html'),'report':str(out/'report.md'),'main_csv':str(out/'latest-on-off.csv'),'cases_csv':str(out/'latest-results.csv'),'micro_csv':str(out/'microbenchmarks.csv'),'manifest':str(out/'integration-manifest.json'),'manifest_sha256':sha(out/'integration-manifest.json'),'file_count':len(files)+1,'primary_cases':10,'configurations':5,'source_manifests_verified':True,'inputs_unchanged':True,'no_npu_launch':True,'no_compile':True,'main_columns':['format','buffers','prefetch','on_us','off_us','delta_us','delta_per_token_us'],'main_rows':[[x['format'],x['input_buffers'],x['prefetch'],x['on_window_us'],x['off_window_us'],x['delta_us'],x['delta_per_token_us']] for x in summary]};text=json.dumps(result,ensure_ascii=False,separators=(',',':'));assert len(text.encode())<3500;print(text)
if __name__=='__main__':main()
