import pathlib,json,csv,hashlib,html,tarfile,io,uuid
R=pathlib.Path('/root/tilexr-build-validation/mxfp8-nopack-380776eb914b-v1');s=json.loads((R/'result.json').read_text())
assert s['sha']=='380776eb914bfc3207ec873b9516b784188acc3b' and s['status']=='PASS' and s['assembly_review_passed']
assert len(s['runs'])==len(s['cases'])==2 and all(x['exit']==0 and x['correctness_passed'] and s['pre-'+x['stage']+'_exit']==s['post-'+x['stage']+'_exit']==0 for x in s['runs'])
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
base=s['baseline_reference'];assert base['sha']=='504e55e387f407486fe99d82924c0a4accc72b40' and base['not_remeasured']
mf=json.loads((R/'source-delta-manifest.json').read_text());assert all(sha(R/'exact-candidate-files'/x['path'])==x['sha256'] for x in mf['files'])
source=pathlib.Path(s['builds'][0]['build_dir']).parent;path='src/ep/kernels/tilexr_ep_mxfp8_quant.h';raw=(source/path).read_bytes();row=next(x for x in mf['base_files'] if x['path']==path);blob=hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest();assert blob==row['blob'];f=R/'common-source-files'/path;f.parent.mkdir(parents=True,exist_ok=True);f.write_bytes(raw)
(R/'common-source-provenance.json').write_text(json.dumps({'base_sha':mf['source_base_sha'],'file':path,'git_blob':blob,'sha256':sha(f)},indent=2))
full=json.loads(pathlib.Path('/root/tilexr-build-validation/mxfp8-prefetch-e2ca9a5aace8-v1/result.json').read_text());assert full['sha']=='e2ca9a5aace806ec6112fb0d0faee420cb4e7903' and full['status']=='PASS'
art=[]
for identity,items in [('3807-nopack',s['builds'][0]['artifacts']),('504e-nosend-reference',base['artifacts']),('e2-full-reference',full['builds'][0]['artifacts'])]:
 for label,x in zip(['host','kernel','actual_loaded_comm_library'],items):assert sha(pathlib.Path(x['path']))==x['sha256'];art.append({'identity':identity,'kind':label,**x})
for name,rows in [('binary-library-hashes.csv',art),('baseline-reference-cases.csv',base['cases']),('full-reference-cases.csv',full['cases'])]:
 with (R/name).open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
for name,n in [('cases.csv',2),('comparison.csv',2),('on-off.csv',1)]:
 with (R/name).open(newline='') as f:assert len(list(csv.DictReader(f)))==n
rows=[]
for identity,cases in [('e2全路径/旧独立参照',full['cases']),('504e无发送保留pack/旧独立参照',base['cases']),('3807本轮无pack无发送',s['cases'])]:
 for x in sorted(cases,key=lambda x:x['kind']!='on'):rows.append({'identity':identity,**x})
cols=['identity','kind','window_cycles_median','window_cycles_min','window_cycles_max','window_assumed_us_median','window_assumed_us_min','window_assumed_us_max','acl_total_init_included_us_median']
table='<table><tr>'+''.join('<th>'+html.escape(k)+'</th>' for k in cols)+'</tr>'+''.join('<tr>'+''.join('<td>'+html.escape(str(x[k]))+'</td>' for k in cols)+'</tr>' for x in rows)+'</table>'
lead='NoPack ON49.1965µs（min49.181/max49.219），OFF11.8125µs（min11.733/max11.885）。ON−OFF37.384µs，即0.2920625µs/token。相比504e保留pack的NoSend ON102.449/OFF53.314µs，分别减少53.2525µs（51.9795%）和41.5015µs（77.8435%）；差分减少11.751µs。'
conclusion='移除payload到发送槽的两段pack后，两条路径窗口均显著下降；ON的均摊窗口为0.38434765625µs/token，OFF为0.09228515625µs/token。当前证据显示pack及其相关依赖对窗口影响很大，但新旧差值包含调度和输入归还依赖的变化，不是两条Copy隔离执行时间；NoPack仍含输入、预取、量化或输入就绪及事件框架，不能称纯量化，也不能计算精确隐藏率。'
config='本轮380776eb914bfc3207ec873b9516b784188acc3b；旧504e55e387f407486fe99d82924c0a4accc72b40保留pack的NoSend，旧e2ca9a5aace806ec6112fb0d0faee420cb4e7903全路径，均未重测。81/CANN9.3，8→12，单sender AIV，双input/prefetch/8slots/V0，NO_PAYLOAD_SEND=ON、NO_PACK=ON，UB130592B，ABI40。N128、5warmup20samples，每CLI单独一个进程。SYS_CNT按assumed_product_rule_1GHz换算，原cycles聚合保留。'
correct='ON/OFF均直接逐字节严格比较token127的7680B平铺逻辑payload，并保留q/scales验证。不使用Wire映射，不宣称最后8或128token全部数值校验，不宣称8192gap验证。OFF最后input保持owned，窗口后witness MTE3copy完成才FreeTensor。Window无远端payload发送，wire_bytes=0；Window后32B timing与7680B witness正常导出。ACL包含7680B witness，旧504e包含65536B witness；ACL差不可当pack成本。'
code='生成码三个量化VF与504e指令体相同，在1028/1078/10a0；Window内无pack VF和远端payload GM写指令。N由参数X3加载，token X8从0开始，每轮DeQue、next-input14336B预取；ON mode0每轮走三个量化VF；循环尾e10递增、e18与N比较，保留128次迭代。最终token同样经过e14 V_MTE3 set/e20 wait/e24 MTE3_V set，退出后8槽wait1170..11b4，MTE3_S11c0/11c8，11cc读结束SYS_CNT；1244 timing32B及12ac flatwitness7680B均在终点后。间接JUMP按PC+signed48字偏移×4解释，标为inferred，不冒称官方ISA契约。最终witness本身不能证明所有迭代，本报告同时给循环和mode分支的生成码证据。'
limits='旧版本为不同时间的独立进程参照，未重跑或随机配对。ON/OFF仍有输入处理/归还依赖差异；NoPack后ON−OFF不是隔离纯quant成本。没有实际MTE2/Vector/MTE3执行区间，不将submit..observe当DMA busy，不计算重叠率。未运行新Trace/PMU/HCCL，各进程前后占用检查通过。EP16无设备任务与本轮重叠。'
per=[]
for x in rows:per.append({'identity':x['identity'],'kind':x['kind'],'tokens':128,'window_us':x['window_assumed_us_median'],'window_us_per_token':x['window_assumed_us_median']/128})
with (R/'per-token-comparison.csv').open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(per[0]));w.writeheader();w.writerows(per)
deltas=[]
for reference,old in [('504e-nosend',base),('e2-full',full)]:
 for x in s['cases']:
  y=next(z for z in old['cases'] if z['kind']==x['kind']);d=y['window_assumed_us_median']-x['window_assumed_us_median'];deltas.append({'reference':reference,'reference_sha':old['sha'],'new_sha':s['sha'],'kind':x['kind'],'old_window_us':y['window_assumed_us_median'],'new_window_us':x['window_assumed_us_median'],'old_minus_new_us':d,'old_minus_new_us_per_token':d/128})
with (R/'all-reference-deltas.csv').open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(deltas[0]));w.writeheader();w.writerows(deltas)
parts=[lead,conclusion,config,correct,code,limits]
page='<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>MXFP8 V2 NoPack对照</title><style>body{font:15px system-ui;max-width:1450px;margin:30px auto;line-height:1.7;padding:16px}table{border-collapse:collapse}td,th{padding:8px;border:1px solid #ddd;text-align:right}section{overflow:auto}p{max-width:1200px}</style><h1>MXFP8 V2：同时关闭pack与远端payload发送</h1>'+''.join('<p>'+html.escape(x)+'</p>' for x in parts[:2])+'<section>'+table+'</section>'+''.join('<p>'+html.escape(x)+'</p>' for x in parts[2:])+'<p><a href="cases.csv">2case CSV</a> · <a href="comparison.csv">新旧差分</a> · <a href="on-off.csv">ON/OFF</a> · <a href="assembly-review.json">生成码审核</a> · <a href="binary-library-hashes.csv">二进制hash</a> · <a href="export-manifest.json">manifest</a></p></html>'
(R/'先看对照.html').write_text(page,encoding='utf-8');(R/'report.md').write_text('# MXFP8 V2 NoPack对照\n\n'+'\n\n'.join(parts)+'\n\n```json\n'+json.dumps(rows,ensure_ascii=False,indent=2)+'\n```\n',encoding='utf-8')
files=[p for p in R.rglob('*') if p.is_file() and 'previous-source' not in p.relative_to(R).parts and p.name!='export-manifest.json'];manifest={'sha':s['sha'],'baseline_sha':base['sha'],'baseline_not_remeasured':True,'new_cases':2,'new_processes':2,'no_payload_send':True,'no_pack':True,'correctness_scope':s['correctness_scope'],'files':[{'path':p.relative_to(R).as_posix(),'bytes':p.stat().st_size,'sha256':sha(p)} for p in sorted(files)]};encoded=json.dumps(manifest,ensure_ascii=False,indent=2).encode();archive=R.parent/('mx-nopack-export-'+uuid.uuid4().hex[:12]+'.tar.gz')
with tarfile.open(archive,'w:gz') as tar:
 for p in files:tar.add(p,arcname=p.relative_to(R).as_posix(),recursive=False)
 info=tarfile.TarInfo('export-manifest.json');info.size=len(encoded);tar.addfile(info,io.BytesIO(encoded))
print(json.dumps({'archive':str(archive),'archive_sha256':sha(archive),'manifest_sha256':hashlib.sha256(encoded).hexdigest(),'sha':s['sha']}))
