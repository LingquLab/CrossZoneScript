import pathlib,runpy,subprocess,json,hashlib,tarfile,shutil,uuid,datetime
REMOTE=r'''
import pathlib,json,hashlib,tarfile,io,uuid,shutil,html,csv
R=pathlib.Path('/root/tilexr-build-validation/quant-transfer-clearfix-8593acaf0d1d-v1');s=json.loads((R/'result.json').read_text())
assert s['status']=='PASS' and s['sha']=='8593acaf0d1dbcb67a738aed81be7f35435ed0fa'
assert len(s['runs'])==4 and len(s['cases'])==16 and all(x['exit']==0 and x['correctness_passed'] for x in s['runs'])
assert len(s['deltas'])==8 and len(s['fits'])==2 and s['host_kernel_definitions_verified']
readme="""# 在线量化与预量化传输对照

测量身份8593acaf0d1dbcb67a738aed81be7f35435ed0fa。README后续6597ddf仅文档，未替换测量身份或数据。81 / CANN9.3 / 8→12 / 固定8slots / INT8 V0 / ABI40，同一Host与Kernel binary。

最关键限制：同wire8192 bytes/token，但input/path不同。在线读BF16 14336bytes/token；INT8还读Smooth28672bytes/token。预量化路径只读7680bytes逻辑payload/token，CPU生成与上传在计时外；还去除了在线一次性payload清零和量化相关同步。因此on-off只是在线quant+input-path额外残差的粗估，不是纯quant因果成本，不能唯一归因量化/某条Div/同步，也不能除以独立purequant实验得到精确隐藏比例。

原生通信、sharedpack480→512、8slots和MTE3发送相同；每token发送8192wire。分别--transfer-mxfp8(mode2)、--transfer-int8(mode3)、--quant-mxfp8(mode0)、--quant-int8(mode1)四进程，每个N16/32/64/128各5warmup20sample。4CLI所有16case数值通过；预量化路径额外逐token核对全部7680逻辑字节，并校验q/scales。每进程前后8/12空闲检查通过，复用原8/12 HCCL与固定Smooth1602201b，无新HCCL/PMU/InstrTimeline。数值验证最终接收输出，不宣称逐采样中间数据均导出。

cases.csv保留16case median/min/max，四个目录内raw-host-output.csv是Host原样聚合输出。comparison.csv为8个Δ行，ΔT/N=(Ton-Toff)/N。fits.json保留on/off四N中位数线性拟合、斜率、截距、R²及每点残差；fit-residuals.csv逐点列出。斜率差及(128-32)批差用于减弱启动项，依赖近似线性假设，不能消除所有路径差异。拟合残差不是置信区间，只有每CLI一次进程内20采样聚合，没有逐样本原始时间戳，不宣称跨轮统计。

主结论：额外残差MX约0.263µs/token，INT8约0.627µs/token。128直差/N、拟合斜率差与32→128批差一致，减弱固定启动项的顾虑，但不证明差异唯一来自量化。purequant d852独立测量约0.3838835/0.7374645µs，仅作不同边界的参考，不做精确hiding计算。本实验主时间来自ACL event，不使用SYS_CNT假设换算。

源码清单见source-delta-manifest.json：1451基线文件校验+9精确覆盖文件，缓存submodule未下载；不冒称完整新Git checkout。provenance含宏、链接、缓存、host/kernel/library SHA256，export-manifest.json记录全部交付文件的源端哈希并在Windows逐个核验。完整日志保留。无新采集，不覆盖旧实验。
"""
readme+='\n本轮单变量修复：7680字节payload Duplicate+PIPE_V从每online token改为循环前一次，匹配main初始化方式。其余Host/helper/CMake/ABI40/8slots不变；Host和library二进制哈希与040相同。编译缓存目录保留040命名，测量身份以859源码与新kernel哈希为准。旧040输出与产物均保留，原二进制已在绿色端prior-compiled-040备份，该大体积备份不重复Windows导出。\n\n128在线MX115.410→111.270us，减少4.140us；INT162.033→157.668us，减少4.365us。off MX77.310→77.3465；off INT76.907→77.5335，+.6265us漂移不可删。拟合residual slope差下降约.036293/.036235us/token，可见小幅贡献，不是所有残差根因；顺序单轮测试而非随机配对，不能完全去除漂移。新residual约.263/.627不能宣称no overlap。\n\nmain已有V_S/S_V与异步MTE3/槽复用，不称ablation的V_S完全额外。main双input buffer vs ablation单buffer仍是未测差异，本轮没有改变，也不认定是瓶颈根因。没有新profiling、纯quant或PMU采集。\n'
assert s['artifacts'][0]['sha256']==s['previous_artifacts'][0]['sha256'] and s['artifacts'][2]['sha256']==s['previous_artifacts'][2]['sha256']
(R/'README.md').write_text(readme,encoding='utf-8');(R/'fits.json').write_text(json.dumps(s['fits'],indent=2))
res=[]
for f in s['fits']:
 for kind in ['on','off']:
  for x in f[kind]['residuals']:res.append({'format':f['format'],'kind':kind,**x})
with (R/'fit-residuals.csv').open('w',newline='') as fp:w=csv.DictWriter(fp,fieldnames=list(res[0]));w.writeheader();w.writerows(res)
rows=''
for d in s['deltas']:
 rows+='<tr><td>'+d['format']+'</td><td>'+str(d['tokens'])+'</td>'+''.join('<td>'+format(d[k],'.6f')+'</td>' for k in ['on_median_us','off_median_us','delta_us','delta_per_token_us'])+'</tr>'
fitrows=''
for f in s['fits']:
 fitrows+='<tr><td>'+f['format']+'</td>'+''.join('<td>'+format(v,'.6f')+'</td>' for v in [f['on']['slope_us_per_token'],f['off']['slope_us_per_token'],f['slope_difference_us_per_token'],f['difference_128_32_us_per_token'],f['on']['max_abs_residual_us'],f['off']['max_abs_residual_us']])+'</tr>'
case_rows=''
for c in s['cases']:case_rows+='<tr><td>'+c['format']+'</td><td>'+c['kind']+'</td><td>'+str(c['tokens'])+'</td>'+''.join('<td>'+str(c[k])+'</td>' for k in ['wire_bytes','median_us','min_us','max_us'])+'<td>PASS</td></tr>'
page='<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>payload clear单变量修复对照</title><style>body{font:16px system-ui;max-width:1250px;margin:30px auto;padding:0 22px;line-height:1.65;background:#f3f6fb;color:#19314a}section{background:white;padding:20px;margin:20px 0;border-radius:12px}.note{background:#fff2dc;border-left:5px solid #ba7000;padding:15px}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}th,td{padding:8px;text-align:right;border-bottom:1px solid #dce5f0}th:first-child,td:first-child{text-align:left}.scroll{overflow:auto}a{color:#155da8}pre{white-space:pre-wrap}</style><h1>payload清零移出循环：040→859</h1><p>测量8593aca · CANN9.3 · 单一binary · 8→12 · 8slots / INT8 V0 · 全16case数值PASS</p><p class="note"><strong>相同wire8192字节，但输入和路径不同。</strong> on每token读BF16 14336字节，INT8另读Smooth28672字节；off读预量化payload7680字节，并省去在线一次性清零和量化同步。Δ不能解释为纯量化成本或精确未掩盖比例。</p><section><h2>整体时延与ΔT/N</h2><div class="scroll"><table><thead><tr><th>format</th><th>N</th><th>on中位µs</th><th>off中位µs</th><th>ΔT µs</th><th>ΔT/N µs/token</th></tr></thead><tbody>'+rows+'</tbody></table></div><p>off为CPU预量化后的传输路径；CPU生成与上传不在计时内。两路径同pack、8slots、MTE3、原生通信。每个case 5次预热+20次采样，Host输出聚合值。</p></section><section><h2>减弱启动项：拟合与批差</h2><div class="scroll"><table><thead><tr><th>format</th><th>on斜率</th><th>off斜率</th><th>斜率差</th><th>32→128差分</th><th>on最大残差µs</th><th>off最大残差µs</th></tr></thead><tbody>'+fitrows+'</tbody></table></div><p>斜率/批差单位µs/token。拟合T(N)=intercept+slope×N，使用16/32/64/128四个中位数；批差为[(Ton128−Ton32)−(Toff128−Toff32)]/96。残差是拟合点的时间误差，不是置信区间。</p><p><strong>本轮粗估：MX≈0.263µs/token，INT8≈0.627µs/token。</strong>128直差、拟合与批差接近，减弱启动项顾虑；没有排除输入路径、清零及同步差异，不泛化为量化唯一原因。</p><p>独立d852纯quant参考0.3838835/0.7374645µs含自身内部同步和loop，边界不同，不相除计算精确hiding。当前实验使用ACL event计时。</p></section><section><h2>原始16case</h2><div class="scroll"><table><thead><tr><th>format</th><th>path</th><th>N</th><th>wire字节</th><th>medianµs</th><th>minµs</th><th>maxµs</th><th>数值</th></tr></thead><tbody>'+case_rows+'</tbody></table></div></section><section><h2>交付入口</h2><ul><li><a href="comparison.csv">8行Δ对照CSV</a> · <a href="cases.csv">16case原始统计CSV</a></li><li><a href="fits.json">完整拟合参数/残差</a> · <a href="fit-residuals.csv">逐点残差CSV</a> · <a href="summary.json">汇总JSON</a></li><li><a href="off-mxfp8/raw-host-output.csv">MX off Host输出</a> · <a href="on-mxfp8/raw-host-output.csv">MX on Host输出</a> · <a href="off-int8/raw-host-output.csv">INT8 off Host输出</a> · <a href="on-int8/raw-host-output.csv">INT8 on Host输出</a></li><li><a href="source-delta-manifest.json">源码来源</a> · <a href="export-manifest.json">导出SHA256</a> · <a href="README.md">说明</a></li></ul><p>没有逐样本时间戳，不生成profiling时间线。README后续6597ddf只改文档，测量身份保持859。</p><details><summary>完整方法与边界</summary><pre>'+html.escape(readme)+'</pre></details></section></html>'
audit='<section><h2>只改每token清零：新旧128 token时延</h2><div class="scroll"><table><thead><tr><th>format</th><th>path</th><th>040 medianµs</th><th>859 medianµs</th><th>旧−新µs</th><th>旧−新µs/token</th></tr></thead><tbody>'
for c in s['comparison_to_040']['cases']:
 if c['tokens']==128:
  audit+='<tr><td>'+c['format']+'</td><td>'+c['kind']+'</td>'+''.join('<td>'+format(c[k],'.6f')+'</td>' for k in ['old_040_median_us','new_859_median_us','old_minus_new_us','old_minus_new_us_per_token'])+'</tr>'
audit+='</tbody></table></div><h2>拟合残差斜率的新旧变化（µs/token）</h2><table><thead><tr><th>format</th><th>040</th><th>859</th><th>旧−新</th></tr></thead><tbody>'
for f in s['comparison_to_040']['fits']:
 audit+='<tr><td>'+f['format']+'</td>'+''.join('<td>'+format(f[k],'.6f')+'</td>' for k in ['old_040_slope_difference_us_per_token','new_859_slope_difference_us_per_token','old_minus_new_slope_difference_us_per_token'])+'</tr>'
audit+='</tbody></table><p>清零修复观察到约0.036µs/token的小幅贡献，并非所有残差根因。<strong>off INT8漂移+.6265µs（128tokens）保留</strong>；这是顺序单轮测试，不是随机配对，不能把所有变化完全归因clear。</p><p class="note">main已有V_S/S_V；main双input vs抽取单input仍未测，本轮不改、不认定为根因。新.263/.627仍含输入与prep路径差异，不能宣称nooverlap。Host/library hash不变，kernel单独变化。测试身份859；6597ddf只改文档。</p><p><a href="old-new-cases.csv">16case新旧时延</a> · <a href="old-new-deltas.csv">新旧Δ/N</a> · <a href="old-new-fits.csv">新旧斜率差</a> · <a href="comparison-to-040.json">完整040对照</a></p></section>'
page=page.replace('<section>',audit+'<section>',1)
(R/'先看对照.html').write_text(page,encoding='utf-8')
prov=R/'provenance';prov.mkdir(exist_ok=True);build=pathlib.Path(s['build_dir'])
shutil.copy2(build/'CMakeCache.txt',prov/'CMakeCache.txt')
for f in build.rglob('flags.make'):
 if 'tilexr_ep_quant_mte_ablation' in str(f) or 'tilexr_quant_mte_ablation.dir' in str(f):shutil.copy2(f,prov/(f.parent.name+'.flags.make'))
shutil.copy2(build/'src/ep/CMakeFiles/tilexr_quant_mte_ablation.dir/link.txt',prov/'link.txt')
(prov/'artifacts.json').write_text(json.dumps({'sha':s['sha'],'study':s['study'],'artifacts':s['artifacts'],'previous_040_artifacts':s['previous_artifacts'],'build_dir':s['build_dir']},indent=2))
files=[f for f in R.rglob('*') if f.is_file() and 'previous-source' not in f.relative_to(R).parts and 'prior-compiled-040' not in f.relative_to(R).parts and f.name!='previous-host']
def digest(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()
manifest={'sha':s['sha'],'devices':[8,12],'send_slots':8,'int8_version':'V0','case_count':16,'per_sample_timestamps_available':False,'files':[{'path':p.relative_to(R).as_posix(),'bytes':p.stat().st_size,'sha256':digest(p)} for p in sorted(files)]}
encoded=json.dumps(manifest,ensure_ascii=False,indent=2).encode();a=R.parent/('quant-transfer-clearfix-green-export-'+uuid.uuid4().hex[:12]+'.tar.gz')
with tarfile.open(a,'w:gz') as tar:
 for p in files:tar.add(p,arcname=p.relative_to(R).as_posix(),recursive=False)
 item=tarfile.TarInfo('export-manifest.json');item.size=len(encoded);tar.addfile(item,io.BytesIO(encoded))
print(json.dumps({'archive':str(a),'archive_sha256':digest(a),'manifest_sha256':hashlib.sha256(encoded).hexdigest(),'sha':s['sha'],'case_count':16}))
'''
def digest(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()
def main():
 m=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 pre=list(m['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10']
 code=REMOTE
 p=subprocess.run(pre+['root@90.90.93.81','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=120)
 pathlib.Path('quant-transfer-clearfix-export-pack.log').write_text(p.stdout+p.stderr);assert p.returncode==0,p.stderr[-350:]
 pack=json.loads(p.stdout);a=pathlib.Path('quant-transfer-'+uuid.uuid4().hex[:12]+'.tar.gz').resolve()
 with a.open('wb') as f:p=subprocess.run(pre+['root@90.90.93.81','cat '+pack['archive']],stdout=f,stderr=subprocess.PIPE,timeout=180)
 assert p.returncode==0 and digest(a)==pack['archive_sha256']
 parent=pathlib.Path('D:/work/UBX攻关/new/int-test');target=parent/'quant-transfer-study-clearfix'
 if target.exists():target=parent/('quant-transfer-study-clearfix-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6])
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
 result={'status':'EXPORTED_VERIFIED','sha':pack['sha'],'destination':str(target),'reader':str(target/'先看对照.html'),'comparison_csv':str(target/'comparison.csv'),'cases_csv':str(target/'cases.csv'),'fits_json':str(target/'fits.json'),'fit_residuals_csv':str(target/'fit-residuals.csv'),'case_count':pack['case_count'],'old_new_cases_csv':str(target/'old-new-cases.csv'),'old_new_fits_csv':str(target/'old-new-fits.csv'),'file_count':len(found),'total_bytes':total,'source_target_sha256_verified':True,'manifest':str(target/'export-manifest.json'),'npu_launch':False,'raw_data_via_hapi':False}
 pathlib.Path('quant-transfer-clearfix-export-result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(result,ensure_ascii=False))
if __name__=='__main__':main()
