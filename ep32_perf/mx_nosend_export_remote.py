import pathlib,json,csv,hashlib,html,tarfile,io,uuid
R=pathlib.Path('/root/tilexr-build-validation/mxfp8-nosend-504e55e387f4-v1');s=json.loads((R/'result.json').read_text())
assert s['sha']=='504e55e387f407486fe99d82924c0a4accc72b40' and s['status']=='PASS' and s['assembly_review_passed']
assert len(s['runs'])==len(s['cases'])==2 and all(x['exit']==0 and x['correctness_passed'] and s['pre-'+x['stage']+'_exit']==s['post-'+x['stage']+'_exit']==0 for x in s['runs'])
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
base=s['baseline_reference'];assert base['sha']=='e2ca9a5aace806ec6112fb0d0faee420cb4e7903' and base['not_remeasured']
mf=json.loads((R/'source-delta-manifest.json').read_text());assert all(sha(R/'exact-candidate-files'/x['path'])==x['sha256'] for x in mf['files'])
source=pathlib.Path(s['builds'][0]['build_dir']).parent;path='src/ep/kernels/tilexr_ep_mxfp8_quant.h';raw=(source/path).read_bytes();row=next(x for x in mf['base_files'] if x['path']==path);blob=hashlib.sha1(b'blob '+str(len(raw)).encode()+b'\0'+raw).hexdigest();assert blob==row['blob'];f=R/'common-source-files'/path;f.parent.mkdir(parents=True,exist_ok=True);f.write_bytes(raw)
(R/'common-source-provenance.json').write_text(json.dumps({'base_sha':mf['source_base_sha'],'file':path,'git_blob':blob,'sha256':sha(f)},indent=2))
art=[]
for identity,items in [('504e-nosend',s['builds'][0]['artifacts']),('e2-send-reference',base['artifacts'])]:
 for label,x in zip(['host','kernel','actual_loaded_comm_library'],items):assert sha(pathlib.Path(x['path']))==x['sha256'];art.append({'identity':identity,'kind':label,**x})
for name,rows in [('binary-library-hashes.csv',art),('baseline-reference-cases.csv',base['cases'])]:
 with (R/name).open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
for name,n in [('cases.csv',2),('comparison.csv',2),('on-off.csv',1)]:
 with (R/name).open(newline='') as f:assert len(list(csv.DictReader(f)))==n
rows=[]
for identity,cases in [('e2发送/旧独立参照',base['cases']),('504e本轮NoSend',s['cases'])]:
 for x in sorted(cases,key=lambda x:x['kind']!='on'):rows.append({'identity':identity,**x})
cols=['identity','kind','window_cycles_median','window_cycles_min','window_cycles_max','window_assumed_us_median','window_assumed_us_min','window_assumed_us_max','acl_total_init_included_us_median']
table='<table><tr>'+''.join('<th>'+html.escape(k)+'</th>' for k in cols)+'</tr>'+''.join('<tr>'+''.join('<td>'+html.escape(str(x[k]))+'</td>' for k in cols)+'</tr>' for x in rows)+'</table>'
lead='NoSend ON102.449µs（min102.435/max102.476），OFF53.314µs（min53.296/max53.331）。ON−OFF49.135µs，即0.3838671875µs/token。旧e2发送ON103.8935/OFF54.768µs，分别减少1.4445µs（1.3904%）和1.454µs（2.6548%）；差分由49.1255变49.135µs，增加0.0095µs。'
conclusion='关闭远端payload发送后，在线路径与预量化路径窗口都只缩短约1.45µs，较大的ON/OFF差距仍存在。本对照不支持远端payload发送占据当前在线窗口的大部分时间；不能据此确定唯一物理瓶颈或计算精确隐藏率。保留了input、prefetch、quant、pack和8槽事件。'
config='测试身份504e55e387f407486fe99d82924c0a4accc72b40，旧独立参照e2ca9a5aace806ec6112fb0d0faee420cb4e7903未重跑。81/CANN9.3，8→12，单sender AIV，MXFP8_ONLY/双input/prefetch/8slots/V0，NO_PAYLOAD_SEND=ON，UB130592B，ABI40。每CLI N128、5warmup20samples，只输出聚合min/median/max；SYS_CNT按assumed_product_rule_1GHz换算，rawcycles保留。'
correct='ON/OFF均严格验证最后8个token120..127的q/scales与7680B逻辑payload（token%8映射）。不宣称128token全部验证，也不宣称8192B wire间隙/填充全部验证。没有接收kernel或读取未写remote。Window远端payload字节为0；Window后32B timing与65536B witness仍copyout，ACL包含此额外copyout，不能把新旧ACL差视为隔离发送成本。'
code='生成码三量化VF与e2逐条归一化相同，pack VF在1148/1178/11c4/11f4保留。循环内无MOV_UB_TO_OUT；仅1344 timing32B、1370 witness65536B、1bb4未启用Trace6176B。起点eac；pack后循环尾回e34，e38 V_MTE3 set、e48 wait、e4c MTE3_V set，最后token经e58/e64到124c，8槽wait1274..12b8、MTE3_S12c4/12cc后12d0读结束SYS_CNT。间接JUMP解释为PC+signed48字偏移×4，标记inferred，非官方ISA契约。额外witness形成可观测数据流，数值校验通过。'
limits='不同时间独立进程对照，非随机配对。ON/OFF input均14336B但准备/归还依赖不同；ON−OFF不是隔离的纯quant因果成本。无硬件执行区间，不把submit到observe画为DMA busy，不计算重叠率。没有新HCCL/Trace/PMU。各进程前后idle均通过。'
parts=[lead,conclusion,config,correct,code,limits]
page='<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>MXFP8 V2 NoSend对照</title><style>body{font:15px system-ui;max-width:1450px;margin:30px auto;line-height:1.7;padding:16px}table{border-collapse:collapse}td,th{padding:8px;border:1px solid #ddd;text-align:right}section{overflow:auto}p{max-width:1200px}</style><h1>MXFP8 V2：保留pack，仅关闭远端payload发送</h1>'+''.join('<p>'+html.escape(x)+'</p>' for x in parts[:2])+'<section>'+table+'</section>'+''.join('<p>'+html.escape(x)+'</p>' for x in parts[2:])+'<p><a href="cases.csv">2case CSV</a> · <a href="comparison.csv">新旧差分</a> · <a href="on-off.csv">ON/OFF</a> · <a href="assembly-review.json">生成码审核</a> · <a href="binary-library-hashes.csv">二进制hash</a> · <a href="export-manifest.json">manifest</a></p></html>'
(R/'先看对照.html').write_text(page,encoding='utf-8');(R/'report.md').write_text('# MXFP8 V2 NoSend对照\n\n'+'\n\n'.join(parts)+'\n\n```json\n'+json.dumps(rows,ensure_ascii=False,indent=2)+'\n```\n',encoding='utf-8')
files=[p for p in R.rglob('*') if p.is_file() and 'previous-source' not in p.relative_to(R).parts and p.name!='export-manifest.json'];manifest={'sha':s['sha'],'baseline_sha':base['sha'],'baseline_not_remeasured':True,'new_cases':2,'new_processes':2,'no_payload_send':True,'correctness_scope':s['correctness_scope'],'files':[{'path':p.relative_to(R).as_posix(),'bytes':p.stat().st_size,'sha256':sha(p)} for p in sorted(files)]};encoded=json.dumps(manifest,ensure_ascii=False,indent=2).encode();archive=R.parent/('mx-nosend-export-'+uuid.uuid4().hex[:12]+'.tar.gz')
with tarfile.open(archive,'w:gz') as tar:
 for p in files:tar.add(p,arcname=p.relative_to(R).as_posix(),recursive=False)
 info=tarfile.TarInfo('export-manifest.json');info.size=len(encoded);tar.addfile(info,io.BytesIO(encoded))
print(json.dumps({'archive':str(archive),'archive_sha256':sha(archive),'manifest_sha256':hashlib.sha256(encoded).hexdigest(),'sha':s['sha']}))
