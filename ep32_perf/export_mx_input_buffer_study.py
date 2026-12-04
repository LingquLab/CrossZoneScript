"""Export completed dbef four-case study, preserving all original logs and SHA256 provenance."""
import pathlib,runpy,subprocess,json,hashlib,tarfile,shutil,uuid,datetime
REMOTE=r'''
import pathlib,json,csv,hashlib,html,tarfile,io,uuid,math
R=pathlib.Path('/root/tilexr-build-validation/mxfp8-input-buffer-dbefa4a4a7e6-v1');s=json.loads((R/'result.json').read_text())
assert s['sha']=='dbefa4a4a7e6633bd4d5f2914835f6f39968d8c7' and s['status']=='PASS' and s['assembly_review_passed']
assert len(s['runs'])==4 and len(s['cases'])==4 and [(x['input_buffers'],x['kind']) for x in s['runs']]==[(1,'on'),(1,'off'),(2,'off'),(2,'on')]
assert all(x['exit']==0 and x['correctness_passed'] for x in s['runs']) and all(s['pre-'+x['stage']+'_exit']==s['post-'+x['stage']+'_exit']==0 for x in s['runs'])
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
mf=json.loads((R/'source-delta-manifest.json').read_text());source_hashes={x['path']:sha(R/'exact-candidate-files'/x['path']) for x in mf['files']}
assert all(source_hashes[x['path']]==x['sha256'] for x in mf['files'])
artifacts=[]
for b in s['builds']:
 assert b['window_requested_ub_bytes']==(116256 if b['input_buffers']==1 else 130592)
 for kind,x in zip(['host','kernel','actual_linked_comm_library'],b['artifacts']):
  assert sha(pathlib.Path(x['path']))==x['sha256'];artifacts.append({'input_buffers':b['input_buffers'],'kind':kind,**x})
with (R/'binary-library-hashes.csv').open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(artifacts[0]));w.writeheader();w.writerows(artifacts)
for name,n in [('cases.csv',4),('comparison.csv',2),('n2-vs-n1.csv',2)]:
 with (R/name).open(newline='') as f:assert len(list(csv.DictReader(f)))==n
c=sorted(s['cases'],key=lambda x:(x['input_buffers'],0 if x['kind']=='on' else 1));ds=s['deltas'];changes=s['changes']
def num(x):return format(x,'.12g') if isinstance(x,(int,float)) else str(x)
def table(rows,cols):return '<div class="scroll"><table><thead><tr>'+''.join('<th>'+html.escape(label)+'</th>' for k,label in cols)+'</tr></thead><tbody>'+''.join('<tr>'+''.join('<td>'+html.escape(num(row[k]))+'</td>' for k,label in cols)+'</tr>' for row in rows)+'</tbody></table></div>'
maincols=[('input_buffers','输入Buffer'),('kind','路径'),('window_cycles_median','窗口cycles中位'),('window_cycles_min','cycles最小'),('window_cycles_max','cycles最大'),('window_assumed_us_median','窗口µs中位'),('window_assumed_us_min','µs最小'),('window_assumed_us_max','µs最大'),('acl_total_init_included_us_median','ACL整核µs中位'),('acl_total_init_included_us_min','ACL最小'),('acl_total_init_included_us_max','ACL最大')]
chart='<svg viewBox="0 0 1000 240" role="img" aria-label="四case设备窗口中位数">'
for i,x in enumerate(c):
 y=18+i*53;width=x['window_assumed_us_median']*6;chart+='<text x="5" y="'+str(y+21)+'">Buffer'+str(x['input_buffers'])+' '+x['kind'].upper()+'</text><rect x="155" y="'+str(y)+'" width="'+str(width)+'" height="32" rx="4" fill="'+('#266abd' if x['kind']=='on' else '#228a77')+'"/><text x="'+str(165+width)+'" y="'+str(y+21)+'">'+num(x['window_assumed_us_median'])+' µs</text>'
chart+='</svg>'
page='''<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>MXFP8输入Buffer 1与2对照</title><style>body{font:15px system-ui,sans-serif;max-width:1500px;margin:30px auto;padding:0 20px;background:#f5f7fa;color:#17324d;line-height:1.7}section{background:white;border:1px solid #dce3eb;border-radius:10px;padding:20px;margin:16px 0}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}td,th{text-align:right;border-bottom:1px solid #dce3eb;padding:8px}.scroll{overflow:auto}.note{background:#fff2d9;padding:14px;border-left:5px solid #c78017}svg{width:100%;max-width:1100px}a{color:#1763a4}code{overflow-wrap:anywhere}</style><h1>MXFP8输入Buffer 1与2：本轮四case对照</h1><p>测量dbefa4a4a7e6633bd4d5f2914835f6f39968d8c7 · 81/CANN9.3 · physical8→12 · 单sender AIV · V0/8发送槽/ABI40</p><section><h2>结果：Buffer2改善OFF，ON窗口基本持平</h2><p>OFF窗口79.0775→54.7525µs，减少24.325µs（30.760962%）；ON窗口103.875→103.8725µs，仅变化−0.0025µs，min/max范围重叠。ON−OFF从24.7975变为49.1200µs，扩大来自OFF变快，不能称为ON退化。</p>'''+chart+'''<p class="note">只比较本轮两版MXFP8-only布局：两边共同移除了INT8 scratch，旧64cb不是本轮1buffer基线。没有新增显式软件预取，输入Buffer数同时改变UB地址与队列管理。本实验未记录真实引擎执行区间，不能从差值求精确隐藏比例或认定唯一硬件根因。</p></section><section><h2>四case：原cycles与设备窗口、ACL整核</h2>'''+table(c,maincols)+'''<p>窗口µs按SYS_CNT假设1GHz换算，来源assumed_product_rule_1GHz，未本轮校准。窗口从首token input-ready后开始，至最终MTE3_S完成；后续token输入计入。ACL另含初始化、首输入与timing copyout，仅作整核次指标。</p></section><section><h2>每版ON/OFF差分</h2>'''+table(ds,[('input_buffers','输入Buffer'),('on_window_us','ON窗口µs'),('off_window_us','OFF窗口µs'),('on_minus_off_us','ON−OFF µs'),('delta_per_token_us','Δ/128 µs'),('on_acl_us','ON ACL µs'),('off_acl_us','OFF ACL µs'),('acl_on_minus_off_us','ACL差µs')])+'''</section><section><h2>Buffer2相对Buffer1</h2>'''+table(changes,[('kind','路径'),('n1_window_us','n1窗口µs'),('n2_window_us','n2窗口µs'),('n2_minus_n1_us','n2−n1 µs'),('n2_over_n1_minus_one_percent','变化%'),('n2_minus_n1_acl_us','ACL变化µs')])+'''<p>窗口差分增加24.3225µs，即每token增加0.19001953125µs。这是两个独立process聚合中位数之差，没有配对随机试验或置信区间；ACL的ON变化+0.346504211µs单独保留。</p></section><section><h2>静态与正确性证据</h2><p>两版共同：MXFP8_ONLY=ON、SEND_SLOTS=8、INT8_VECTOR_SCALE=OFF；唯一配置变量INPUT_BUFFERS=1/2。原缓存工具链和公共flags继承，生成Host/kernel宏一致。每版实际加载comm库hash相同。专用布局不分配coeff/fp32/half/scalar，只保留输入队列、28672B work、7680B payload、65536B output和32B窗口记录；Window请求UB 116256/130592B。</p><p>生成码输入descriptor从一份14336B变为两份；work/payload/output地址随之从14336/43008/50688改为28672/57344/65024。sender中Set/Wait/Barrier静态类型计数两版一致，窗口首边界保留BAR.ALL/MTE2_S/V_S→SYS_CNT→S_V，尾MTE3_S后SYS_CNT；不据静态计数推算动态阻塞。MXFP8 kernel没有Smooth GM→UB复制，也没有INT8 helper函数。</p><p class="note">四process全部通过既有MX q/scales严格校验；transfer还逐字节验证7680B逻辑payload。完整8192B已接收，但未逐字节校验wire间隙/填充，不能声称fullwire PASS；这是校验范围，不是NPU错误。未修改候选或Host。</p><p>固定执行顺序n1 ON、n1 OFF、n2 OFF、n2 ON；每process N128、5warmup+20保留samples，前后占用检查均通过。原匹配8/12 HCCL资格及Smooth1602201b复用；无重跑HCCL、Trace、PMU、InstrTimeline、纯quant或MTE-only。Host仅输出聚合median/min/max，没有逐sample原始时间戳。</p></section><section><h2>数据与来源文件</h2><ul><li><a href="cases.csv">四case完整CSV</a> · <a href="comparison.csv">ON/OFF差分</a> · <a href="n2-vs-n1.csv">n2对n1变化</a></li><li><a href="binary-library-hashes.csv">Host/kernel/实际comm库hash</a> · <a href="assembly-review.json">生成码审核</a> · <a href="result.json">完整实机receipt</a></li><li><a href="source-delta-manifest.json">源码12文件与基线来源</a> · <a href="export-manifest.json">导出文件hash清单</a> · <a href="report.md">中文报告</a></li><li>四process完整stdout/stderr位于logs/n1-on、n1-off、n2-off、n2-on；各case目录保留raw-host-output.csv。n1/n2目录保留CMakeCache、flags、link、汇编与静态inventory。</li></ul><p>源码来源a482基线1451文件校验加dbef精确12文件覆盖，不冒称完整新Git checkout。依赖pin不变，无依赖下载；所有输出独立保存，不覆盖旧结果。</p></section></html>'''
(R/'先看对照.html').write_text(page,encoding='utf-8')
report=['# MXFP8输入Buffer1与2实机对照','', '测量身份：'+s['sha'],'','结论：OFF窗口下降24.325µs（30.760962%），ON窗口变化−0.0025µs，基本持平。ON−OFF扩大来自OFF变快，不是ON变慢。不能据此算精确隐藏率或归因唯一硬件原因。','', '|输入buffer|路径|cycles median|min|max|window assumed µs median|min|max|ACL median|min|max|','|---|---|---|---|---|---|---|---|---|---|---|']
for x in c:report.append('|'+ '|'.join(num(x[k]) for k,label in maincols)+'|')
report+=['','## ON/OFF差分','',json.dumps(ds,ensure_ascii=False,indent=2),'','## n2相对n1','',json.dumps(changes,ensure_ascii=False,indent=2),'','## 口径与限制','',*['- '+x for x in s['limitations']],'','四process前后idle均通过；复用Smooth1602201b和原匹配HCCL资格，没有额外NPU采集/编译。无显式软件预取；两版共同减INT8 UB，旧64cb不作为1buffer基线。输入均14336B/token、wire8192B；MX kernel无Smooth复制。输入buffer1/2请求UB116256/130592B，地址与队列管理变化也包含在本次配置差异中。','', '正确性：MX q/scales与transfer7680逻辑payload严格校验通过；完整8192已接收，但未逐字节校验间隙/填充，不称fullwire PASS。','', '每process5warmup20samples，原始stdout/stderr、原Host聚合CSV完整保留，不伪造逐sample时间戳。周期换算使用1GHz assumed_product_rule_1GHz；ACL次指标含整核。无Trace实际执行区间，不能精确拆解重叠。','', '源码及生成码证据：source-delta-manifest.json、exact-candidate-files、n1/n2 CMakeCache/flags/link/kernel.disassembly/assembly-inventory、assembly-review.json。配置公共flags仅输入buffer宏不同；二进制和实际库路径/hash位于binary-library-hashes.csv。']
(R/'report.md').write_text('\n'.join(report),encoding='utf-8')
assert source_hashes=={x['path']:sha(R/'exact-candidate-files'/x['path']) for x in mf['files']}
files=[p for p in R.rglob('*') if p.is_file() and 'previous-source' not in p.relative_to(R).parts and p.name!='export-manifest.json']
manifest={'sha':s['sha'],'devices':[8,12],'single_sender_aiv':True,'cases':4,'processes':4,'input_buffers':[1,2],'send_slots':8,'int8_version':'V0','mxfp8_only':True,'abi_bytes':40,'requested_window_ub_bytes':[116256,130592],'source_target_hash_algorithm':'SHA256','correctness_scope':s['correctness_scope'],'files':[{'path':p.relative_to(R).as_posix(),'bytes':p.stat().st_size,'sha256':sha(p)} for p in sorted(files)]}
encoded=json.dumps(manifest,ensure_ascii=False,indent=2).encode();archive=R.parent/('mx-input-export-'+uuid.uuid4().hex[:12]+'.tar.gz')
with tarfile.open(archive,'w:gz') as tar:
 for p in files:tar.add(p,arcname=p.relative_to(R).as_posix(),recursive=False)
 info=tarfile.TarInfo('export-manifest.json');info.size=len(encoded);tar.addfile(info,io.BytesIO(encoded))
print(json.dumps({'archive':str(archive),'archive_sha256':sha(archive),'manifest_sha256':hashlib.sha256(encoded).hexdigest(),'sha':s['sha']}))
'''
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 p=subprocess.run(pre+['root@90.90.93.81','/usr/bin/python3 -'],input=REMOTE,capture_output=True,text=True,timeout=120);pathlib.Path('mx-input-export-pack.log').write_text(p.stdout+p.stderr);assert p.returncode==0,p.stderr[-1500:];pack=json.loads(p.stdout)
 archive=pathlib.Path('mx-input-export-'+uuid.uuid4().hex[:12]+'.tar.gz').resolve()
 with archive.open('wb') as f:p=subprocess.run(pre+['root@90.90.93.81','cat '+pack['archive']],stdout=f,stderr=subprocess.PIPE,timeout=180)
 assert p.returncode==0 and sha(archive)==pack['archive_sha256']
 parent=pathlib.Path('D:/work/UBX攻关/new/int-test');target=parent/'mxfp8-input-buffer-study'
 if target.exists():target=parent/('mxfp8-input-buffer-study-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6])
 target.mkdir(parents=True);actual=pathlib.Path(chr(92)*2+'?'+chr(92)+str(target.resolve()))
 with tarfile.open(archive,'r:gz') as tar:
  for item in tar:
   rel=pathlib.PurePosixPath(item.name);assert item.isfile() and not rel.is_absolute() and '..' not in rel.parts;f=actual.joinpath(*rel.parts);f.parent.mkdir(parents=True,exist_ok=True)
   with tar.extractfile(item) as src,f.open('xb') as dst:shutil.copyfileobj(src,dst,1048576)
 mf=actual/'export-manifest.json';assert sha(mf)==pack['manifest_sha256'];manifest=json.loads(mf.read_text(encoding='utf-8'));total=mf.stat().st_size
 for x in manifest['files']:
  f=actual.joinpath(*pathlib.PurePosixPath(x['path']).parts);assert f.stat().st_size==x['bytes'] and sha(f)==x['sha256'];total+=x['bytes']
 found={p.relative_to(actual).as_posix() for p in actual.rglob('*') if p.is_file()};assert found=={x['path'] for x in manifest['files']}|{'export-manifest.json'}
 result={'status':'EXPORTED_VERIFIED','sha':pack['sha'],'destination':str(target),'reader':str(target/'先看对照.html'),'report':str(target/'report.md'),'cases_csv':str(target/'cases.csv'),'comparison_csv':str(target/'comparison.csv'),'n2_vs_n1_csv':str(target/'n2-vs-n1.csv'),'binary_library_hashes_csv':str(target/'binary-library-hashes.csv'),'manifest':str(target/'export-manifest.json'),'manifest_sha256':pack['manifest_sha256'],'file_count':len(found),'total_bytes':total,'source_target_sha256_verified':True,'no_npu_launch':True,'raw_logs_via_hapi':False};text=json.dumps(result,ensure_ascii=False);assert len(text.encode())<3500;pathlib.Path('mx-input-export-result.json').write_text(text,encoding='utf-8');print(text)
if __name__=='__main__':main()
