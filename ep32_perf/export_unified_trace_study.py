import pathlib,runpy,subprocess,json,hashlib,tarfile,shutil,uuid,datetime
REMOTE=r'''
import pathlib,json,hashlib,tarfile,io,uuid,shutil,html,csv
R=pathlib.Path('/root/tilexr-build-validation/quant-transfer-unified-64cb2827b784-v1');s=json.loads((R/'result.json').read_text())
assert s['status']=='PASS' and s['sha']=='64cb2827b784e49608d194a2d87d48f31c54b832' and s['assembly_review_passed']
assert len(s['runs'])==9 and all(x['exit']==0 and x['correctness_passed'] for x in s['runs']) and len(s['window_cases'])==16 and len(s['trace_summaries'])==4
captures={};perfetto=[];trace_rows=[];tail_rows=[]
stages=[('T1-T0 input_quant','input_quant_to_ready_us'),('T2-T1 payload_prep','payload_preparation_including_reclaim_us'),('T3-T2 intent_gate','payload_ready_to_submit_intent_us'),('send_submission_gap','send_submission_interval_us'),('reclaim120','steady_reclaim_wait_us'),('tail8','tail_drain_wait_us')]
for t in s['trace_summaries']:
 rawpath=R/t['raw_relative'];perfpath=R/t['perfetto_relative'];raw=json.loads(rawpath.read_text());perf=json.loads(perfpath.read_text());meta=perf['metadata']
 assert raw['schema_version']==meta['schema_version']==2 and len(raw['tokens'])==128 and len(perf['traceEvents'])==902
 assert meta['cycles_per_second']==1000000000 and meta['frequency_source']=='assumed_product_rule_1GHz'
 origin=raw['start'];timeline={'start':0,'drain':raw['drain']-origin,'logical_mode':raw['logical_mode'],'tokens':[{k:v if k=='token' else v-origin for k,v in row.items()} for row in raw['tokens']]}
 key=t['format']+'-'+t['kind'];captures[key]={'raw':timeline,'raw_origin_cycle':str(origin),'us_per_cycle':1e6/meta['cycles_per_second'],'label':key,'cycles':t['raw_relative'],'perfetto':t['perfetto_relative']};perfetto.append(t['perfetto_relative'])
 for name,key in stages:trace_rows.append({'format':t['format'],'kind':t['kind'],'stage':name,**t[key]})
 tail_rows.extend({'format':t['format'],'kind':t['kind'],**row} for row in t['tail_tokens'])
for name,rows in [('trace-stage-stats.csv',trace_rows),('trace-tail-waits.csv',tail_rows)]:
 with (R/name).open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
fit_rows=[]
for f in s['window_fits']:
 for metric in ['device','acl']:
  for kind in ['on','off']:
   for row in f[metric][kind]['residuals']:fit_rows.append({'format':f['format'],'metric':metric,'kind':kind,**row})
with (R/'window-fit-residuals.csv').open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(fit_rows[0]));w.writeheader();w.writerows(fit_rows)
def table(rows,cols):
 def value(v):return format(v,'.9g') if isinstance(v,(int,float)) else str(v)
 return '<div class="scroll"><table><thead><tr>'+''.join('<th>'+html.escape(label)+'</th>' for key,label in cols)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+html.escape(value(row[key]))+'</td>' for key,label in cols)+'</tr>' for row in rows)+'</tbody></table></div>'
tables='<section><h2>主结果：独立device window与ACL整核</h2>'+table(s['window_deltas'],[('format','格式'),('tokens','N'),('on_window_us','on window µs'),('off_window_us','off window µs'),('window_delta_us','Δ window µs'),('window_delta_per_token_us','Δ/N µs'),('on_acl_us','on ACL µs'),('off_acl_us','off ACL µs')])+'<p>N128：MX device Δ24.8095µs，0.193824µs/token；INT8 Δ47.877µs，0.374039µs/token。ACL差分单独保留于CSV。</p></section>'
fr=[]
for f in s['window_fits']:
 for metric in ['device','acl']:
  x=f[metric];fr.append({'format':f['format'],'metric':metric,'slope_difference':x['slope_difference_us_per_token'],'difference128_32':x['difference_128_32_us_per_token'],'on_max_residual':x['on']['max_abs_residual_us'],'off_max_residual':x['off']['max_abs_residual_us']})
tables+='<section><h2>拟合斜率差与残差</h2>'+table(fr,[('format','格式'),('metric','计时'),('slope_difference','斜率差µs/token'),('difference128_32','32→128差分'),('on_max_residual','on最大残差µs'),('off_max_residual','off最大残差µs')])+'<p>四N中位数拟合，残差不是置信区间。device斜率差约MX0.192243、INT8 0.373963µs/token；ACL约0.192207/0.373722。输入读取字节匹配，但两边queueFree/准备依赖不同，不能据此求exact hiding。</p></section>'
tables+='<section><h2>Trace阶段统计：仅诊断</h2>'+table([{'format':t['format'],'kind':t['kind'],'q_p50':t['input_quant_to_ready_us']['p50'],'prep_p50':t['payload_preparation_including_reclaim_us']['p50'],'gate_p50':t['payload_ready_to_submit_intent_us']['p50'],'wait_p50':t['steady_reclaim_wait_us']['p50'],'wait_max':t['steady_reclaim_wait_us']['max'],'tail_max':t['tail_drain_wait_us']['max'],'span':t['trace_start_to_drain_us']} for t in s['trace_summaries']],[('format','格式'),('kind','路径'),('q_p50','T1−T0 p50'),('prep_p50','T2−T1 p50'),('gate_p50','T3−T2 p50'),('wait_p50','回收p50'),('wait_max','回收max'),('tail_max','尾drain max'),('span','Trace总窗口')])+'<p>单位µs；全部mean/min/p50/p90/p99/max在trace-stage-stats.csv，尾8个逐项在trace-tail-waits.csv。Trace与device window边界、代码路径和观察开销不同，即使Trace跨度更短，也不能称为负开销或同条件加速。</p></section>'
tables+='<details><summary>16case完整窗口/ACL统计（min/median/max见CSV）</summary>'+table(s['window_cases'],[('format','格式'),('kind','路径'),('tokens','N'),('window_cycles_median','cycles median'),('window_cycles_min','min cycles'),('window_cycles_max','max cycles'),('window_assumed_us_median','window µs median'),('acl_total_init_included_us_median','ACL µs median')])+'</details>'
page=HTML_TEMPLATE.replace('__SHA__',s['sha']).replace('__TABLES__',tables).replace('__CAPTURES__',json.dumps(captures,ensure_ascii=False,separators=(',',':')))
(R/'先看对照.html').write_text(page,encoding='utf-8')
readme="""# 统一matched-input、device window与六字段Token Trace

测量身份64cb2827b784e49608d194a2d87d48f31c54b832，81/CANN9.3/8→12，ABI40、V0、8slots。9进程：一次INT8严格边界校验、四window CLI共16case、四trace CLI各128token。全部数值PASS，每进程前后空闲检查；复用匹配HCCL与Smooth1602201b，无重跑HCCL、PMU、InstrTimeline或算法优化。

on/off每row输入均14336B，off前7680B为CPU预量化payload、余下补零；INT8两路径均额外读28672B Smooth。window原mode5/7进入Smooth28672B生成码0x764，未被DCE；其他specialization亦保留。发送每token8192wire，pack/slots/MTEgate不变，但queueFree位置和准备依赖不同。因此当前Δ仍不能称精确未隐藏量化时间，即便输入字节已匹配。

Window mode4..7归一化0..3。首token DeQue后BAR.ALL/MTE2_S/V_S，SYS_CNT begin@7ac，再S_V；最终MTE3_S后SYS_CNT end@185c。第一token读入排除、后续token读入计入。ACL整核另含init、首输入和timing-copyout。每window N16/32/64/128各5warmup20sample，保存Host原样计数/µs median/min/max聚合；没有逐sample时间戳，不伪造。

主窗口N128：MX on103.879/off79.0695µs，Δ24.8095、Δ/N .19382421875；INT8 on149.963/off102.086，Δ47.877、Δ/N .3740390625。四N device slope差约.192243/.373963µs/token，ACL斜率差约.192207/.373722，全部拟合及逐点残差保留。不能与旧input7680的transfer基线混算。

Trace是独立采集，每CLI5instrumented warmup+1retained128。schema2：T0=q_begin（读入前），T1=q_ready（input/quant就绪观测），T2=payload_ready（回收+pack后的V_S观测），T3=send_submit（意图），slot_wait_begin，T4=completion_observed（在t+8复用或尾drain时才读取）。6176B=772u64，128×6字段加header/padding，总UB194112<194560。每份902个Perfetto事件，四份原始cycles和Perfetto均保留。

T1−T0含输入/量化/依赖；T2−T1含槽回收与pack，不是纯Vector指令区间。T2的Trace-only V_S、时间戳、事件和UB布局会扰动执行，Trace窗口不替代主device window。T3非DMA实际issue确认；T4仅完成上界，禁止画T3到T4为DMA busy或推精确执行区间/隐藏比例。短回收wait含事件/cycle读取开销，不能独立判定唯一瓶颈。尾8个drain独列。

中文HTML提供主窗口表、ACL对照、四采集切换、Token范围及五轨诊断图。各采集独立时间原点，不能叠成同时执行；HTML只对展示副本减去origin，原始cycles JSON与Host Perfetto不修改。SYS_CNT默认1GHz，来源assumed_product_rule_1GHz，未本轮校准。图与统计均标假设单位。

403发生在大RESULT POST回传：原33,733B结果已绿色完整备份，摘要压缩后恢复，没有重跑实验。结果、原始日志和Trace均保留，分批回传仅控制HAPI摘要大小。导出走绿色内文件传送，raw不经过HAPI。

source-delta-manifest记录a482基线1451文件校验+12精确覆盖文件及依赖pin不变，不冒称完整新Git checkout。编译/宏/链接/二进制hash、反汇编/静态审核、16case和四Trace均纳入export-manifest，Windows逐文件SHA256核验；旧目录不覆盖。reference-7ae仅作来源记录，不混入本轮主表。prior-compiled-7ae备份保留绿色端，不重复导出。
"""
(R/'README.md').write_text(readme,encoding='utf-8')
prov=R/'provenance';prov.mkdir(exist_ok=True);build=pathlib.Path(s['build_dir']);shutil.copy2(build/'CMakeCache.txt',prov/'CMakeCache.txt')
for f in build.rglob('flags.make'):
 if 'tilexr_quant_mte_ablation.dir' in str(f) or 'tilexr_ep_quant_mte_ablation' in str(f):shutil.copy2(f,prov/(f.parent.name+'.flags.make'))
shutil.copy2(build/'src/ep/CMakeFiles/tilexr_quant_mte_ablation.dir/link.txt',prov/'link.txt')
(prov/'artifacts.json').write_text(json.dumps({'sha':s['sha'],'study':s['study'],'clock':s['clock'],'artifacts':s['artifacts'],'build_dir':s['build_dir']},indent=2))
files=[f for f in R.rglob('*') if f.is_file() and not any(x in f.relative_to(R).parts for x in ['previous-source','prior-compiled-7ae'])]
def digest(p):
 h=hashlib.sha256()
 with p.open('rb') as fp:
  for b in iter(lambda:fp.read(1048576),b''):h.update(b)
 return h.hexdigest()
manifest={'sha':s['sha'],'devices':[8,12],'abi_bytes':40,'send_slots':8,'int8_version':'V0','window_cases':16,'trace_captures':4,'trace_schema':2,'events_each':902,'perfetto_files':perfetto,'files':[{'path':f.relative_to(R).as_posix(),'bytes':f.stat().st_size,'sha256':digest(f)} for f in sorted(files)]}
encoded=json.dumps(manifest,ensure_ascii=False,indent=2).encode();archive=R.parent/('unified-trace-green-export-'+uuid.uuid4().hex[:12]+'.tar.gz')
with tarfile.open(archive,'w:gz') as tar:
 for f in files:tar.add(f,arcname=f.relative_to(R).as_posix(),recursive=False)
 item=tarfile.TarInfo('export-manifest.json');item.size=len(encoded);tar.addfile(item,io.BytesIO(encoded))
print(json.dumps({'archive':str(archive),'archive_sha256':digest(archive),'manifest_sha256':hashlib.sha256(encoded).hexdigest(),'sha':s['sha'],'perfetto_files':perfetto}))
'''
def digest(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()
def main():
 m=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 pre=list(m['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10']
 template=pathlib.Path(__file__).with_name('unified_trace_reader.html').read_text(encoding='utf-8')
 code='HTML_TEMPLATE='+repr(template)+'\n'+REMOTE
 p=subprocess.run(pre+['root@90.90.93.81','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=120)
 pathlib.Path('unified-trace-export-pack.log').write_text(p.stdout+p.stderr);assert p.returncode==0,p.stderr[-350:]
 pack=json.loads(p.stdout);a=pathlib.Path('unified-trace-'+uuid.uuid4().hex[:12]+'.tar.gz').resolve()
 with a.open('wb') as f:p=subprocess.run(pre+['root@90.90.93.81','cat '+pack['archive']],stdout=f,stderr=subprocess.PIPE,timeout=180)
 assert p.returncode==0 and digest(a)==pack['archive_sha256']
 parent=pathlib.Path('D:/work/UBX攻关/new/int-test');target=parent/'quant-transfer-unified-trace-study'
 if target.exists():target=parent/('quant-transfer-unified-trace-study-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6])
 target.mkdir(parents=True);actual=pathlib.Path('\\\\?\\'+str(target.resolve()))
 with tarfile.open(a,'r:gz') as tar:
  for item in tar:
   rel=pathlib.PurePosixPath(item.name);assert item.isfile() and not rel.is_absolute() and '..' not in rel.parts
   f=actual.joinpath(*rel.parts);f.parent.mkdir(parents=True,exist_ok=True)
   with tar.extractfile(item) as src,f.open('xb') as dst:shutil.copyfileobj(src,dst,1048576)
 mf=actual/'export-manifest.json';assert digest(mf)==pack['manifest_sha256'];manifest=json.loads(mf.read_text(encoding='utf-8'));total=mf.stat().st_size
 for row in manifest['files']:
  f=actual.joinpath(*pathlib.PurePosixPath(row['path']).parts);assert f.stat().st_size==row['bytes'] and digest(f)==row['sha256'];total+=row['bytes']
 expected={x['path'] for x in manifest['files']}|{'export-manifest.json'};found={p.relative_to(actual).as_posix() for p in actual.rglob('*') if p.is_file()};assert found==expected
 result={'batch':3,'status':'EXPORTED_VERIFIED','sha':pack['sha'],'destination':str(target),'reader':str(target/'先看对照.html'),'window_cases_csv':str(target/'window-cases.csv'),'window_comparison_csv':str(target/'window-comparison.csv'),'trace_stats_csv':str(target/'trace-stage-stats.csv'),'perfetto_files':[str(target.joinpath(*pathlib.PurePosixPath(x).parts)) for x in manifest['perfetto_files']],'events_each':902,'file_count':len(found),'total_bytes':total,'source_target_sha256_verified':True,'manifest':str(target/'export-manifest.json'),'manifest_sha256':pack['manifest_sha256'],'npu_launch':False,'raw_data_via_hapi':False}
 assert len(json.dumps(result,ensure_ascii=False).encode('utf-8'))<3500
 pathlib.Path('unified-trace-export-result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(result,ensure_ascii=False))
if __name__=='__main__':main()
