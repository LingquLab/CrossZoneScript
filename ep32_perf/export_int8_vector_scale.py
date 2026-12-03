import pathlib,runpy,subprocess,json,hashlib,tarfile,shutil,uuid,datetime
REMOTE=r'''
import pathlib,json,hashlib,tarfile,io,uuid,shutil,html as htmlmod
R=pathlib.Path('/root/tilexr-build-validation/int8-vector-scale-73272c32d482-v1');s=json.loads((R/'result.json').read_text())
assert s['status']=='PASS' and s['sha']=='73272c32d482dc1f4f2adb29fdd01be4b2a89c96'
assert len(s['runs'])==6 and all(x['correctness_passed'] and x['exit']==0 for x in s['runs']) and len(s['cases'])==2
captures={};perfetto=[]
for c in s['cases']:
 version=c['int8_version'];rawpath=R/c['raw_relative'];tracepath=R/c['trace_relative']
 raw=json.loads(rawpath.read_text());trace=json.loads(tracepath.read_text())
 assert raw['send_slots']==8 and raw['int8_version']==version and trace['metadata']['int8_version']==version
 assert len(raw['tokens'])==128 and len(trace['traceEvents'])==773
 assert trace['metadata']['cycles_per_second']==1000000000
 summary={'quant_submission_to_ready_us':c['qdur_us'],'send_submission_interval_us':c['send_interval_us'],'trace_start_to_drain_us':c['trace_start_to_drain_us'],'off_event_median_us':c['off_median_us']}
 captures[version]={'sha':s['sha'],'int8_version':version,'send_slots':8,'us_per_cycle':1e6/trace['metadata']['cycles_per_second'],'raw':raw,'summary':summary,'perfetto':c['trace_relative'],'cycles':c['raw_relative']};perfetto.append(c['trace_relative'])
T=HTML_TEMPLATE
T=T.replace('AIV 单 Token 诊断阅读图','INT8 V0／V1 Vector scale对照').replace('从一个 AIV 看 Token 的供数与发送提交','INT8 V0／V1 · 固定8槽对照')
T=T.replace('MXFP8 · 897 实测','V0 · Scalar scale').replace('INT8 · warm54 实测，仅离线改名','V1 · Vector scale')
T=T.replace("'mxfp8'","'V0'").replace("'int8'","'V1'")
T=T.replace("'测量身份 '+c.sha", "c.int8_version+' · 测量身份 '+c.sha")
T=T.replace('u=x=>(x-raw.start)/1000','u=x=>(x-raw.start)*c.us_per_cycle').replace('/1000','*c.us_per_cycle')
T=T.replace('到已有／新增 V_S 确认后的 Q_READY','到最终 V_S 及scale输出就绪后的 Q_READY')
T=T.replace('MXFP8 为观察就绪而新增 V_S，会扰动原流水。','本轮V0的Q_READY在scale存储之后，V1在全部输出就绪之后；两版使用对齐后的新边界，未混用旧trace。')
T=T.replace('MXFP8：5次 instrumented 预热 + 1次保留；off 基准单独测量。INT8：复用 warm54 的同样预热后原始记录，没有重新采集。','本轮统一73272c3、固定8槽。两版均先通过16行边界数值检查；off各5次预热+20次采样，trace各5次预热+1次保留。V1显式使用precisionMode=true与PRECISION_0ULP_FTZ_FALSE进行两次Div，保留d=1/alpha和原Cast序列。')
T=T.replace('c16 的旧异常记录没有删除。','旧测量和c16异常记录均未覆盖。')
rows={c['int8_version']:c for c in s['cases']};v0=rows['V0'];v1=rows['V1'];regression=(v1['off_median_us']/v0['off_median_us']-1)*100
intro='<section><h2>整体off性能：128 Token，固定8槽</h2><table><thead><tr><th>版本</th><th>中位数 µs</th><th>min / max µs</th><th>16行边界检查</th></tr></thead><tbody>'
for version in ['V0','V1']:
 c=rows[version];intro+='<tr><td>'+version+'</td><td>'+str(c['off_median_us'])+'</td><td>'+str(c['off_min_us'])+' / '+str(c['off_max_us'])+'</td><td>exact q / strict scale PASS</td></tr>'
intro+='</tbody></table><p><strong>本轮V1时延增加 '+format(regression,'.2f')+'%。</strong>这是一次基准进程内20次采样的对照；不是跨轮统计。该显式高精度Vector方案未带来收益，尚不能把回退归因到某条Div或某个同步。</p><h2>trace：供数节奏与槽回收等待</h2><table><thead><tr><th>版本</th><th>Q_BEGIN→Q_READY p50</th><th>发送意图间隔 p50</th><th>120次回收等待 p50 / max</th><th>末次Q_READY→drain</th></tr></thead><tbody>'
for version in ['V0','V1']:
 c=rows[version];w=c['steady_reclaim_wait_us'];intro+='<tr><td>'+version+'</td><td>'+format(c['qdur_us']['p50'],'.3f')+'</td><td>'+format(c['send_interval_us']['p50'],'.3f')+'</td><td>'+format(w['p50'],'.3f')+' / '+format(w['max'],'.3f')+'</td><td>'+format(c['last_qready_to_drain_us'],'.3f')+'</td></tr>'
intro+='</tbody></table><p>单位µs，按假设1GHz换算。两版均无大于0.1µs的稳态槽回收等待；这不能独立证明纯Vector唯一瓶颈。尾8个drain等待分布与每token记录保存在summary中。</p><p class="note">V1同时改变Scalar同步、Vector Div/Mul与scale存储方式，不能把全部差异归于移除Scalar同步。边界检查覆盖零、正负常量、mixed、sparse、±1e-20、±1e20与分数；q逐项完全相等，scale要求relative1e-5+8denorm_min且零必须完全相等，拒绝nonfinite。该集合不穷尽，也不保证Smooth后是完美舍入tie。每个trace只有一次预热后保留采集；未采PMU，不推断Vector活动占比。</p></section>'
intro+='<p>V1显式0ULP_FTZ_FALSE实现可能有额外成本，但本轮尚未定因。V0默认OFF保持不变，不采用V1作为优化。README后续e1531f7仅文档，测试身份仍为732；41c的首轮失败是编译错误，未启动NPU，保留于failed-compilation-41c目录。</p>'
T=T.replace('<section>',intro+'<section>',1).replace('__CAPTURES__',json.dumps(captures,ensure_ascii=False))
(R/'先看对照.html').write_text(T,encoding='utf-8')
(R/'中文阅读说明.txt').write_text('先看HTML顶部off性能与回收wait表，再切换V0/V1查看Token图。测量身份统一73272c32，固定8slots ABI40，Smooth SHA1602201b不变，复用8/12 HCCL。两版CANN9.3编译及check/off/trace均通过。V1 off时延约增加9.86%，Qready及提交节奏也变长，两版无明显8槽回收反压。不能唯一归因某条Div/同步，也不能宣称Vector唯一瓶颈。Q_BEGIN到Q_READY含读入/依赖与输出就绪；发送仅意图，完成观测仅上界，绝不画submit到observed的DMA busy条。回收wait含事件/cycle读开销。1GHz为产品规则假设，保留rawcycles；off ACL event与trace start/drain边界不同。旧数据不覆盖。',encoding='utf-8')
prov=R/'provenance';prov.mkdir(exist_ok=True)
for build in s['builds']:
 version=build['int8_version'];directory=pathlib.Path(build['build_dir']);d=prov/version;d.mkdir(exist_ok=True)
 cache=directory/'CMakeCache.txt'
 info=dict(build);info['cmake_cache_sha256']=hashlib.sha256(cache.read_bytes()).hexdigest();info['slot_cache_line']=[x for x in cache.read_text().splitlines() if x.startswith(('TILEXR_ABLATION_SEND_SLOTS:','TILEXR_ABLATION_INT8_VECTOR_SCALE:'))]
 (d/'configuration.json').write_text(json.dumps(info,indent=2))
 for f in directory.rglob('flags.make'):
  if 'tilexr_quant_mte_ablation.dir' in str(f) or 'tilexr_ep_quant_mte_ablation' in str(f):shutil.copy2(f,d/(f.parent.name+'.flags.make'))
failure=pathlib.Path('/root/tilexr-build-validation/int8-vector-scale-41c053c454e2-v1')
prior=json.loads((failure/'result.json').read_text());assert prior['status']=='STOPPED' and not prior['experiment_launched'] and not prior['runs']
fd=R/'failed-compilation-41c';fd.mkdir(exist_ok=True)
for f in [failure/'result.json',*sorted((failure/'logs').glob('build-sV0.*'))]:
 assert f.is_file();shutil.copy2(f,fd/f.name)
(fd/'README.txt').write_text('Candidate41c CANN compile failed in V0 before NPU launch: helper DivAlgo namespace and VF induction variable errors. This is not an NPU runtime/numerical failure. Fixed candidate732 subsequently built and passed. Original failure receipt/logs retained unchanged.',encoding='utf-8')
files=[]
for name in ['result.json','summary.json','comparison.csv','README.txt','中文阅读说明.txt','先看对照.html','source-delta-manifest.json']:
 p=R/name;assert p.is_file();files.append(p)
files.extend(p for p in R.glob('*.log') if p.is_file())
files.extend(p for p in R.glob('pre-*.json') if p.is_file());files.extend(p for p in R.glob('post-*.json') if p.is_file())
for name in ['V0','V1','failed-compilation-41c','logs','provenance','exact-candidate-files']:files.extend(p for p in (R/name).rglob('*') if p.is_file())
assert len(files)==len(set(files))
def digest(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()
manifest={'sha':s['sha'],'devices':[8,12],'send_slots':[8],'versions':['V0','V1'],'correctness_processes':6,'perfetto_files':perfetto,'files':[{'path':p.relative_to(R).as_posix(),'bytes':p.stat().st_size,'sha256':digest(p)} for p in files]}
encoded=json.dumps(manifest,ensure_ascii=False,indent=2).encode();a=R.parent/('int8-vector-scale-green-export-'+uuid.uuid4().hex[:12]+'.tar.gz')
with tarfile.open(a,'w:gz') as tar:
 for p in files:tar.add(p,arcname=p.relative_to(R).as_posix(),recursive=False)
 item=tarfile.TarInfo('export-manifest.json');item.size=len(encoded);tar.addfile(item,io.BytesIO(encoded))
print(json.dumps({'archive':str(a),'archive_sha256':digest(a),'manifest_sha256':hashlib.sha256(encoded).hexdigest(),'perfetto_files':perfetto,'cases':len(s['cases']),'events_each':773,'sha':s['sha']}))
'''
def digest(p):
 h=hashlib.sha256()
 with p.open('rb') as f:
  for b in iter(lambda:f.read(1048576),b''):h.update(b)
 return h.hexdigest()
def main():
 template=pathlib.Path(__file__).with_name('reader897_template.html').read_text()
 m=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
 pre=list(m['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10']
 code='HTML_TEMPLATE='+repr(template)+'\n'+REMOTE
 p=subprocess.run(pre+['root@90.90.93.81','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=120)
 pathlib.Path('int8-vector-scale-export-pack.log').write_text(p.stdout+p.stderr);assert p.returncode==0,p.stderr[-350:]
 pack=json.loads(p.stdout);a=pathlib.Path('int8-vector-scale-'+uuid.uuid4().hex[:12]+'.tar.gz').resolve()
 with a.open('wb') as f:p=subprocess.run(pre+['root@90.90.93.81','cat '+pack['archive']],stdout=f,stderr=subprocess.PIPE,timeout=180)
 assert p.returncode==0 and digest(a)==pack['archive_sha256']
 parent=pathlib.Path('D:/work/UBX攻关/new/int-test');target=parent/'int8-vector-scale-study'
 if target.exists():target=parent/('int8-vector-scale-study-'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d-%H%M%S')+'-'+uuid.uuid4().hex[:6])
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
 for relative in manifest['perfetto_files']:
  obj=json.loads(actual.joinpath(*pathlib.PurePosixPath(relative).parts).read_text());assert len(obj['traceEvents'])==773
 result={'status':'EXPORTED_VERIFIED','sha':pack['sha'],'destination':str(target),'reader':str(target/'先看对照.html'),'comparison_csv':str(target/'comparison.csv'),'perfetto_files':[str(target.joinpath(*pathlib.PurePosixPath(x).parts)) for x in manifest['perfetto_files']],'events_each':773,'file_count':len(found),'total_bytes':total,'source_target_sha256_verified':True,'manifest':str(target/'export-manifest.json'),'npu_launch':False,'raw_data_via_hapi':False}
 pathlib.Path('int8-vector-scale-export-result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(result,ensure_ascii=False))
if __name__=='__main__':main()
