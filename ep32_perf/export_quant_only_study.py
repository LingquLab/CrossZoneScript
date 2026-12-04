import pathlib,runpy,subprocess,json,hashlib,tarfile,shutil,uuid,datetime
REMOTE=r'''
import pathlib,json,hashlib,tarfile,io,uuid,shutil,html,csv
R=pathlib.Path('/root/tilexr-build-validation/quant-only-d852d9c8bdca-v1');s=json.loads((R/'result.json').read_text())
assert s['status']=='PASS' and s['sha']=='d852d9c8bdca44f57d61de09c3ac62fa353209dd'
assert s['assembly_review_passed'] and len(s['runs'])==2 and all(x['exit']==0 and x['correctness_passed'] for x in s['runs'])
cases={x['mode']:x for x in s['cases']};ratio=cases['int8_v0']['loop_cycles_median']/cases['mxfp8']['loop_cycles_median']
rows=''
for mode in ['mxfp8','int8_v0']:
 c=cases[mode];rows+='<tr><td>'+mode+'</td>'+''.join('<td>'+format(c[k],'.9g')+'</td>' for k in ['loop_cycles_median','loop_cycles_min','loop_cycles_max','per_quant_cycles_median','per_quant_assumed_us_median','acl_total_us_median_including_copyout'])+'</tr>'
readme="""# UB驻留1000次量化循环对照

测量身份：d852d9c8bdca44f57d61de09c3ac62fa353209dd。README后续de22a66仅文档，不改变实验身份。81 / CANN9.3.0 / Ascend950PR / 单AIV单卡8，无TileXRcomm、HCCL、跨卡、PMU或profiling时间线。

一个BF16 Token，H7168与固定Smooth预先搬入UB，padding初始化及预载等待均在begin之前。MX原ComputeMaxExp/ComputeScale/ComputeFp8Data，INT8V0每次PrepareToken及完整Smooth/AbsMax/ScalarScale/原Cast，在UB重复1000次。循环保留算法所需内部同步与每次PIPE_V，不包含GM搬运、pack或send；不是纯Vector指令时间，也不是单条Div耗时。MX不使用Smooth而INT8使用，保持原算法。

零输入进程两mode各一次，数值通过。正常进程两mode各5次预热+20次采样，校验每个mode最终iteration的全部q/scales，未逐中间iteration验证。raw-host-output.csv为Host原样输出的20样本聚合median/min/max，并非20份逐样本时间戳；Host未输出per-sample raw cycles，本包不伪造。

loop_cycles为begin/end SYS_CNT差；每次量化计数是loop/1000，包含loop控制、真实依赖、边界gate与循环前部分设置的均摊开销。1GHz为assumed_product_rule_1GHz，非本轮精确校准。INT8/MX同一计数频率下ratio不依赖此换算假设。ACL事件计时包含整个kernel的copyin/copyout，另列不能冒充loop时延。不同边界不得推断负开销，也不能和原传输实验直接相减。

assembly-review.json和完整kernel.disassembly.txt证明：X23初值0xfffffc18=2^32-1000，每次加1，u32扩展比较在1000次后溢出退出，两个mode计算体保留在回跳路径。预载BAR.ALL/MTE2_S/V_S在begin0x3e4之前；S_V0x4c4/0x4d4在begin之后、loop之前；结束BAR.ALL0x708/V_S0x718在end0x71c之前，GM输出在end之后。未增加periterationPIPE_ALL。静态汇编证据不等于逐指令完成时间。

本轮是单进程内采样，不能宣称跨轮统计或将差异唯一归因某个Div/Scalar同步。默认V0不改变。原始日志和完整编译证据保留，无新增采集。

源码入口：exact-candidate-files/src/ep/kernels/tilexr_ep_quant_only.cpp；Host同目录tilexr_ep_quant_only_host.cpp；共享ABI同目录tilexr_ep_quant_only_abi.h。原MX依赖头额外保存在dependency-source；原始9文件发布清单和1451个base文件校验见source-delta-manifest.json。缓存基线+精确覆盖的组合不冒称完整新Git checkout。
"""
(R/'README.md').write_text(readme,encoding='utf-8')
shutil.copy2(R/'raw-host-output.csv',R/'comparison.csv')
page='<!doctype html><html lang="zh-CN"><meta charset="utf-8"><title>1000次纯量化循环对照</title><style>body{font:16px system-ui;max-width:1200px;margin:32px auto;padding:0 22px;color:#192c42;line-height:1.65;background:#f4f7fb}section{background:white;padding:20px;border-radius:12px;margin:20px 0}table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}th,td{padding:9px;border-bottom:1px solid #d7e1ed;text-align:right}td:first-child,th:first-child{text-align:left}.scroll{overflow:auto}.note{border-left:4px solid #bd7200;padding:12px;background:#fff5df}a{color:#195caa}pre{white-space:pre-wrap}</style><h1>单AIV · UB驻留1000次量化</h1><p>单卡8 · CANN9.3 · H7168 · INT8 V0 · 测量身份d852d9c</p><section><h2>核心结果</h2><p><strong>INT8 V0 / MXFP8 循环计数比 '+format(ratio,'.6f')+'倍。</strong>这个比值不依赖两者共用的1GHz换算假设。每次量化计数为1000次循环窗口的均摊值。</p><div class="scroll"><table><thead><tr><th>mode</th><th>loop中位计数</th><th>loop最小计数</th><th>loop最大计数</th><th>均摊计数/次</th><th>假设µs/次</th><th>ACL整核µs</th></tr></thead><tbody>'+rows+'</tbody></table></div><p>每mode 5次预热+20次采样；全零与正常输入的最终q/scales数值校验均通过。</p><p class="note">无pack或发送；循环包含原量化依赖、内部V↔S同步、PIPE_V和循环控制，不能称为纯Vector指令耗时。1GHz是假设，不是本次校准。ACL整核时间包括GM copyin/copyout，与loop计时分开。收益/差异未定因到某条Div。</p></section><section><h2>文件入口</h2><ul><li><a href="raw-host-output.csv">Host原始聚合CSV</a> · <a href="comparison.csv">对照CSV</a> · <a href="summary.json">汇总JSON</a></li><li><a href="assembly-review.json">汇编验证证据</a> · <a href="kernel.disassembly.txt">完整反汇编</a></li><li><a href="exact-candidate-files/src/ep/kernels/tilexr_ep_quant_only.cpp">Kernel源码入口</a> · <a href="exact-candidate-files/src/ep/kernels/tilexr_ep_quant_only_host.cpp">Host源码入口</a> · <a href="exact-candidate-files/src/ep/kernels/tilexr_ep_quant_only_abi.h">ABI</a></li><li><a href="source-delta-manifest.json">源码来源清单</a> · <a href="export-manifest.json">SHA256导出清单</a> · <a href="README.md">完整说明</a></li></ul><p>Host仅输出20样本聚合值，没有per-sample原始时间戳；本包没有伪造逐样本记录。无需profiling时间线。</p></section><section><h2>方法与限制</h2><pre>'+html.escape(readme)+'</pre></section></html>'
(R/'先看对照.html').write_text(page,encoding='utf-8')
prov=R/'provenance';prov.mkdir(exist_ok=True);build=pathlib.Path(s['build_dir'])
shutil.copy2(build/'CMakeCache.txt',prov/'CMakeCache.txt')
for f in build.rglob('flags.make'):
 if 'tilexr_ep_quant_only' in str(f) or 'tilexr_quant_only.dir' in str(f):shutil.copy2(f,prov/(f.parent.name+'.flags.make'))
f=build/'src/ep/CMakeFiles/tilexr_quant_only.dir/link.txt';shutil.copy2(f,prov/'quant-only-link.txt')
(prov/'artifacts.json').write_text(json.dumps({'sha':s['sha'],'artifacts':s['artifacts'],'objdump':s['objdump'],'disassembly_sha256':s['disassembly_sha256'],'no_tilexr_comm_link_verified':s['no_tilexr_comm_link_verified']},indent=2))
files=[f for f in R.rglob('*') if f.is_file() and 'previous-source' not in f.relative_to(R).parts]
def digest(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()
manifest={'sha':s['sha'],'devices':[8],'iterations':1000,'single_aiv':True,'per_sample_timestamps_available':False,'files':[{'path':p.relative_to(R).as_posix(),'bytes':p.stat().st_size,'sha256':digest(p)} for p in sorted(files)]}
encoded=json.dumps(manifest,ensure_ascii=False,indent=2).encode();a=R.parent/('quant-only-green-export-'+uuid.uuid4().hex[:12]+'.tar.gz')
with tarfile.open(a,'w:gz') as tar:
 for p in files:tar.add(p,arcname=p.relative_to(R).as_posix(),recursive=False)
 item=tarfile.TarInfo('export-manifest.json');item.size=len(encoded);tar.addfile(item,io.BytesIO(encoded))
print(json.dumps({'archive':str(a),'archive_sha256':digest(a),'manifest_sha256':hashlib.sha256(encoded).hexdigest(),'sha':s['sha'],'loop_ratio':ratio}))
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
 pathlib.Path('quant-only-1000-export-pack.log').write_text(p.stdout+p.stderr);assert p.returncode==0,p.stderr[-350:]
 pack=json.loads(p.stdout);a=pathlib.Path('quant-only-1000-'+uuid.uuid4().hex[:12]+'.tar.gz').resolve()
 with a.open('wb') as f:p=subprocess.run(pre+['root@90.90.93.81','cat '+pack['archive']],stdout=f,stderr=subprocess.PIPE,timeout=180)
 assert p.returncode==0 and digest(a)==pack['archive_sha256']
 parent=pathlib.Path('D:/work/UBX攻关/new/int-test');target=parent/'quant-only-1000-study'
 if target.exists():target=parent/('quant-only-1000-study-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6])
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
 result={'status':'EXPORTED_VERIFIED','sha':pack['sha'],'destination':str(target),'reader':str(target/'先看对照.html'),'raw_aggregate_csv':str(target/'raw-host-output.csv'),'comparison_csv':str(target/'comparison.csv'),'kernel_source':str(target/'exact-candidate-files/src/ep/kernels/tilexr_ep_quant_only.cpp'),'host_source':str(target/'exact-candidate-files/src/ep/kernels/tilexr_ep_quant_only_host.cpp'),'assembly_review':str(target/'assembly-review.json'),'file_count':len(found),'total_bytes':total,'source_target_sha256_verified':True,'manifest':str(target/'export-manifest.json'),'loop_ratio':pack['loop_ratio'],'npu_launch':False,'raw_data_via_hapi':False}
 pathlib.Path('quant-only-1000-export-result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(result,ensure_ascii=False))
if __name__=='__main__':main()
