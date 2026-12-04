"""Run only the reviewed quant-only artifact on confirmed-idle logical/physical8."""
import pathlib,json,hashlib,subprocess,shlex,time,os,re,csv,io,shutil
ORIGINAL=pathlib.Path('/root/tilexr-build-validation/quant-only-d852d9c8bdca-v1')
R=pathlib.Path('/root/tilexr-build-validation/quant-only-repeat-d852-v2')
G=pathlib.Path('/root/tilexr-build-validation/quant-mte-a482452e0d33-gates-v1')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
 prior=json.loads((ORIGINAL/'result.json').read_text());assert prior['sha']=='d852d9c8bdca44f57d61de09c3ac62fa353209dd' and prior['status']=='PASS' and prior['assembly_review_passed'] and prior['no_tilexr_comm_link_verified']
 assert not R.exists(),'Repeat receipt already exists; inspect before any launch, do not replay'
 R.mkdir();(R/'logs').mkdir();s={k:prior[k] for k in ['sha','host','cann_version','devices','single_aiv','kernel_abi_bytes','timing_bytes','iterations','int8_version','build_dir','artifacts','disassembly_sha256','no_tilexr_comm_link_verified']};s.update(root=str(R),measurement_run_id='quant-only-repeat-d852-v2',prior_run_root=str(ORIGINAL),status='REUSE_VALIDATION',experiment_launched=False,compiled=False,hccl_run=False,pmu_run=False)
 shutil.copy2(ORIGINAL/'kernel.disassembly.txt',R/'kernel.disassembly.txt');shutil.copy2(ORIGINAL/'source-delta-manifest.json',R/'source-delta-manifest.json');shutil.copy2(ORIGINAL/'result.json',R/'prior-result.json')
 def save():(R/'result.json').write_text(json.dumps(s,indent=2))
 try:
  source=pathlib.Path(s['build_dir']).parent;manifest=json.loads((R/'source-delta-manifest.json').read_text());pure_paths=['src/ep/kernels/tilexr_ep_quant_only.cpp','src/ep/kernels/tilexr_ep_quant_only_abi.h','src/ep/kernels/tilexr_ep_quant_only_host.cpp','src/ep/kernels/tilexr_ep_ablation_int8.h'];source_rows=[]
  for name in pure_paths:
   expected=next(x for x in manifest['files'] if x['path']==name);assert sha(source/name)==expected['sha256'],'Purequant source differs '+name;snapshot=R/'exact-candidate-files'/name;snapshot.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(source/name,snapshot);source_rows.append({'path':name,'sha256':sha(source/name)})
  common='src/ep/kernels/tilexr_ep_mxfp8_quant.h';expected=next(x for x in manifest['base_files'] if x['path']==common);data=(source/common).read_bytes();assert hashlib.sha1(b'blob '+str(len(data)).encode()+b'\0'+data).hexdigest()==expected['blob'];source_rows.append({'path':common,'sha256':sha(source/common)})
  (R/'source-reuse-verification.json').write_text(json.dumps({'purequant_sha':s['sha'],'same_source_and_algorithm_headers':True,'files':source_rows,'global_transfer_candidate_not_relabelled':True},indent=2))
  build=pathlib.Path(s['build_dir']);prov=R/'provenance';prov.mkdir();shutil.copy2(build/'CMakeCache.txt',prov/'CMakeCache.txt');link=build/'src/ep/CMakeFiles/tilexr_quant_only.dir/link.txt';assert 'tile-comm' not in link.read_text();shutil.copy2(link,prov/'link.txt')
  for f in build.rglob('flags.make'):
   if 'tilexr_ep_quant_only' in str(f) or 'tilexr_quant_only.dir' in str(f):shutil.copy2(f,prov/(f.parent.name+'.flags.make'))
  for item in s['artifacts']:assert sha(pathlib.Path(item['path']))==item['sha256']
  asm=(R/'kernel.disassembly.txt').read_text();assert sha(R/'kernel.disassembly.txt')==s['disassembly_sha256']
  ins={}
  for line in asm.splitlines():
   m=re.match(r'\s*([0-9a-f]+):\s+[0-9a-f]+\s+(.+)',line)
   if m:ins[int(m[1],16)]=m[2].strip()
  checks={0x3cc:'BAR.ALL',0x3d4:'WAIT_FLAG.MTE2.S',0x3e0:'WAIT_FLAG.V.S',0x3e4:'SYS_CNT',0x4c4:'SET_FLAG.S.V',0x4d4:'WAIT_FLAG_V.S',0x4c8:'#64536',0x4d8:'#65535',0x58c:'ZEROEXT.u32',0x590:'ADDI',0x594:'ZEROEXT.u32',0x598:'CMP.EQ.s64',0x59c:'0x5a4',0x5a0:'0x708',0x5a8:'0x4f4',0x534:'VF',0x560:'VF',0x584:'VF',0x5fc:'VF',0x604:'SET_FLAG_V.S',0x608:'WAIT_FLAG.V.S',0x624:'DIV.f32',0x634:'DIV.f32',0x64c:'SET_FLAG.S.V',0x65c:'WAIT_FLAG_V.S',0x6cc:'VF',0x6d8:'0x58c',0x704:'0x58c',0x708:'BAR.ALL',0x718:'WAIT_FLAG.V.S',0x71c:'SYS_CNT'}
  for addr,text in checks.items():assert text in ins[addr],'Reviewed assembly changed at '+hex(addr)
  review={'sha':s['sha'],'disassembly_sha256':s['disassembly_sha256'],'review':'Static control flow and actual generated instruction checks, not exact source-line mapping','loop_count':1000,'counter_register':'X23','counter_initial_u32':4294966296,'counter_reason':'MOVI64536 then MOVK65535 at16 bits forms 0xfffffc18 = 2^32-1000. Each traversal increments by1; CMP of zero-extended u32 against incremented64 exits at the1000th increment on overflow. Both mode paths return to0x58c; no quant loop DCE.','mx_vf_sites':['0x534','0x560','0x584'],'int8_vf_sites':['0x5fc','0x6cc'],'int8_scalar_div_sites':['0x624','0x634'],'boundary_order':'preload BAR.ALL/MTE2_S/V_S -> SYS_CNT0x3e4 -> S_V0x4c4/0x4d4 -> mode loop -> BAR.ALL0x708/V_S0x718 -> SYS_CNT0x71c -> GM output/timing','verified_instructions':{hex(k):ins[k] for k in checks},'limitations':['Boundary sync and setup within the two SYS_CNT reads contribute fixed overhead.','Retained PipeBarrierV and existing INT8 V_S/S_V dependencies are part of this quant implementation.','Static assembly is evidence of retained work, not a new per-instruction completion trace.']}
  (R/'assembly-review.json').write_text(json.dumps(review,indent=2));s['assembly_review_passed']=True;save()
  checker=G/'check_npu_status.py';assert sha(checker)=='7b7b4658bc974bf43b333756a1ac4cf590e73e9fa37139d0de9e59202d96e0b9'
  cfg=R/'env_list.json';cfg.write_text(json.dumps({'version':1,'environments':[{'name':'quant-only-device8','ssh':'local','devices':[8]}]}))
  smooth=G/'smooth.fp32';assert sha(smooth)=='1602201b0fb3597daa5f1be338a3c37cb7320617d98c7f04184465d69414e52e'
  s['smooth_metadata']=json.loads((G/'smooth.metadata.json').read_text());s['clock']={'clock':'SYS_CNT via GetSystemCycle','cycles_per_second':1000000000,'frequency_source':'assumed_product_rule_1GHz'}
  s['fixture']={'H':7168,'dtype':'BF16','zero_check':'all zero','normal':'h%32==0 ? 4.0f : (int((h*17)%257)-128)/32.0f; convert by high16bits of FP32','GM_copyin_per_launch':'oneTokenBF16 + Smooth once before begin','mxfp8_uses_smooth':False,'int8_uses_smooth':True,'scope':'existing MX three routines vs INT8 V0 PrepareToken+full quant repeated1000; not equal mathematical formats'}
  native='set -eo pipefail\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nunset ASCEND_RT_VISIBLE_DEVICES ASCEND_VISIBLE_DEVICES NPU_VISIBLE_DEVICES ASCEND_DEVICE_ID TILEXR_TRACE_CYCLES_PER_SECOND\n'
  def idle(stage):
   p=subprocess.run(['/usr/bin/python3',str(checker),str(cfg),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=135);(R/(stage+'.json')).write_text(p.stdout);s[stage+'_exit']=p.returncode;save();assert p.returncode==0 and json.loads(p.stdout)['safe_to_use'],'Device8 not confirmed idle'
  s['runs']=[]
  binary=pathlib.Path(s['artifacts'][0]['path']);kernel=pathlib.Path(s['artifacts'][1]['path'])
  for kind in ['zero','normal']:
   work=R/kind;work.mkdir(exist_ok=False);idle('pre-'+kind)
   args=['timeout','--kill-after=10s','180s',str(binary),str(kernel),str(smooth),'8']+(['--check-zero'] if kind=='zero' else [])
   s.update(status='RUNNING',stage=kind,experiment_launched=True,last_command=shlex.join(args));save();start=time.monotonic()
   with (R/'logs'/(kind+'.stdout')).open('wb') as out,(R/'logs'/(kind+'.stderr')).open('wb') as err:p=subprocess.run(['/bin/bash','--noprofile','--norc','-c',native+'exec '+shlex.join(args)],cwd=work,stdout=out,stderr=err,timeout=210)
   stdout=(R/'logs'/(kind+'.stdout')).read_text(errors='replace');stderr=(R/'logs'/(kind+'.stderr')).read_text(errors='replace')
   run={'kind':kind,'exit':p.returncode,'wall_seconds':time.monotonic()-start,'command':shlex.join(args)}
   if kind=='zero':passed=p.returncode==0 and all('QUANT_ONLY_ZERO_PASS mode='+str(m) in stdout for m in [0,1]);run['pass_markers']=[x for x in stdout.splitlines() if x.startswith('QUANT_ONLY_ZERO_')]
   else:
    lines=[x for x in stdout.splitlines() if x.startswith(('mode,iterations,','mxfp8,','int8_v0,'))];rows=list(csv.DictReader(io.StringIO('\n'.join(lines))));passed=p.returncode==0 and len(rows)==2 and {x['mode'] for x in rows}=={'mxfp8','int8_v0'} and all(x['iterations']=='1000' and float(x['loop_cycles_min'])>0 for x in rows)
    run['csv']=lines
    if passed:
     (R/'raw-host-output.csv').write_text('\n'.join(lines)+'\n');s['cases']=[{k:v if k=='mode' else float(v) for k,v in x.items()} for x in rows]
   passed=passed and 'iterations=1000 int8_version=V0' in stderr and 'assumed_product_rule_1GHz' in stderr
   run['correctness_passed']=passed;s['runs'].append(run);save()
   if not passed:s['first_errors']=[x[:500] for x in (stderr+'\n'+stdout).splitlines() if re.search(r'error|failed|mismatch|invalid|exception',x,re.I)][:10]
   idle('post-'+kind)
   assert passed,'Quant-only '+kind+' numerical/runtime failure'
  assert len(s['cases'])==2
  s['limitations']=['SYS_CNT frequency assumed1GHz, not calibrated here.','Loop timing includes algorithm-required synchronization, loop control, and once-per-loop-window gates/setup; perquant is window/1000.','GM copyin/preload/padding and final GM output/timing writes excluded from loop timing.','ACL event covers full kernel including copyin/copyout; report separately.','Host provides20-sample aggregate median/min/max, not individual sample timestamps; do not fabricate per-sample raw cycles.','Correctness checks full output of last iteration after each mode; not every intermediate iteration.','MX does not apply Smooth; INT8 does, matching the existing algorithms.','One normal process runs both modes,20retained after5warmups per mode; no claim of cross-run statistics.']
  (R/'summary.json').write_text(json.dumps({k:s[k] for k in ['sha','devices','iterations','clock','cases','fixture','limitations']},indent=2))
  source=pathlib.Path(s['build_dir']).parent
  for item in source_rows:assert sha(source/item['path'])==item['sha256'],'Purequant source changed during run'
  for item in s['artifacts']:assert sha(pathlib.Path(item['path']))==item['sha256'],'Binary changed during repeat'
  old={x['mode']:x for x in prior['cases']};s['comparison_to_prior']=[{'mode':x['mode'],'old_per_quant_us':old[x['mode']]['per_quant_assumed_us_median'],'new_per_quant_us':x['per_quant_assumed_us_median'],'new_minus_old_us':x['per_quant_assumed_us_median']-old[x['mode']]['per_quant_assumed_us_median']} for x in s['cases']]
  for name,rs in [('cases.csv',s['cases']),('comparison-to-prior.csv',s['comparison_to_prior'])]:
   with (R/name).open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(rs[0]));w.writeheader();w.writerows(rs)
  dep=source/'src/ep/kernels/tilexr_ep_mxfp8_quant.h';dst=R/'dependency-source/src/ep/kernels/tilexr_ep_mxfp8_quant.h';dst.parent.mkdir(parents=True);shutil.copy2(dep,dst)
  s.update(status='PASS',experiment_exit=0);save()
 except Exception as ex:s.update(status='STOPPED',error=type(ex).__name__+': '+str(ex)[:500]);save()
 brief={k:s.get(k) for k in ['sha','measurement_run_id','status','root','stage','devices','iterations','assembly_review_passed','cases','comparison_to_prior','error','first_errors']};brief.update(compiled=False,hccl_run=False,pmu_run=False,process_count=len(s.get('runs',[])));text=json.dumps(brief,separators=(',',':'));assert len(text.encode())<3500;print(text)
 if s['status']=='STOPPED':
  import sys
  print(json.dumps({'error':s.get('error'),'first_errors':s.get('first_errors',[])}),file=sys.stderr);raise SystemExit(1)
if __name__=='__main__':main()
