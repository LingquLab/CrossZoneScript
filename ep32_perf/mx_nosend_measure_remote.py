"""Validate prefetch generated scheduling, then two authorized Window processes only."""
import pathlib,json,hashlib,re,subprocess,shlex,time,csv,io,sys,shutil
R=pathlib.Path('/root/tilexr-build-validation/mxfp8-nosend-504e55e387f4-v1');G=pathlib.Path('/root/tilexr-build-validation/quant-mte-a482452e0d33-gates-v1');PAIR=pathlib.Path('/root/tilexr-build-validation/quant-mte-59ed61ed374a-pipe-v1/pair8-12-pipe-v1')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
 s=json.loads((R/'result.json').read_text());assert s['sha']=='504e55e387f407486fe99d82924c0a4accc72b40' and not s['experiment_launched'] and not s.get('runs'),'Inspect receipt; unknown or launched work must never replay'
 assert s['status']=='BUILT_NEEDS_ASSEMBLY_REVIEW'
 if not (R/'build-result.before-measure.json').exists():shutil.copy2(R/'result.json',R/'build-result.before-measure.json')
 def save():(R/'result.json').write_text(json.dumps(s,indent=2))
 native='set -eo pipefail\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nunset ASCEND_RT_VISIBLE_DEVICES ASCEND_VISIBLE_DEVICES NPU_VISIBLE_DEVICES ASCEND_DEVICE_ID TILEXR_TRACE_CYCLES_PER_SECOND\n'
 try:
  b=s['builds'][0];assert b['input_buffers']==2 and b['mxfp8_prefetch'] and b['window_requested_ub_bytes']==130592;source=pathlib.Path(b['build_dir']).parent;mf=json.loads((R/'source-delta-manifest.json').read_text())
  for x in mf['files']:assert sha(source/x['path'])==x['sha256']
  for x in b['artifacts']:assert sha(pathlib.Path(x['path']))==x['sha256']
  for f in (R/'n2').glob('*.flags.make'):assert all(d in f.read_text() for d in ['TILEXR_ABLATION_INPUT_BUFFERS=2','TILEXR_ABLATION_MXFP8_ONLY=1','TILEXR_ABLATION_INT8_ONLY=0','TILEXR_ABLATION_MXFP8_PREFETCH=1','TILEXR_ABLATION_SEND_SLOTS=8','TILEXR_ABLATION_INT8_VECTOR_SCALE=0'])
  assert b['no_payload_send']
  for f in (R/'n2').glob('*.flags.make'):assert 'TILEXR_ABLATION_NO_PAYLOAD_SEND=1' in f.read_text()
  detail=json.loads((R/'nosend-static-inventory.json').read_text());assert all(x[2] for x in detail['quant_bodies_equal_e2'])
  asm=R/'n2/kernel.disassembly.txt';assert sha(asm)==b['disassembly_sha256'];ins={};sym=''
  for line in asm.read_text().splitlines():
   m=re.match(r'^\s*([0-9a-f]+) <(.+)>:$',line)
   if m:sym=m[2];continue
   m=re.match(r'\s*([0-9a-f]+):\s+[0-9a-f]+\s+(.+)',line)
   if m and sym=='tilexr_ep_quant_mte_ablation$local':ins[int(m[1],16)]=re.sub(r'\s+',' ',re.sub(r'<[^>]*>','',m[2])).strip()
  for pc,t in [(0xe94,'BAR.ALL'),(0xe9c,'WAIT_FLAG.MTE2.S'),(0xea8,'WAIT_FLAG.V.S'),(0xeac,'SYS_CNT'),(0x1050,'VF'),(0x10a0,'VF'),(0x10c8,'VF'),(0x1148,'VF'),(0x1178,'VF'),(0x11c4,'VF'),(0x11f4,'VF'),(0xe38,'SET_FLAG_V.MTE3'),(0xe48,'WAIT_FLAG.V.MTE3'),(0xe4c,'SET_FLAG.MTE3.V'),(0x12c4,'SET_FLAG.MTE3.S'),(0x12cc,'WAIT_FLAG.MTE3.S'),(0x12d0,'SYS_CNT')]:assert t in ins[pc],hex(pc)
  dma=[pc for pc,x in ins.items() if 'MOV_UB_TO_OUT' in x];assert dma==[0x1344,0x1370,0x1bb4]
  assert ins[0x1218]=='JUMP X12' and ins[0x1248]=='JUMP X12' and ins[0xe30]=='JUMPI #3688'
  # Sign-extended48-bit word offsets are inferred, as in earlier generated-code reviews.
  assert 0x1218+(65287-65536)*4==0xe34 and 0x1248+(65275-65536)*4==0xe34
  assert ins[0xe3c]=='CMP.EQ.s64 X22, X3' and ins[0xe50]=='JUMPCI #3672' and ins[0xe58]=='MOVI X0, #250'
  assert 0xe64+250*4==0x124c
  review={'sha':s['sha'],'status':'PASS_FOR_TWO_WINDOW_PROCESSES','quant_bodies_equal_e2':detail['quant_bodies_equal_e2'],'window_begin':'0xeac','window_end':'0x12d0','loop_payload_dma_count':0,'only_sender_GM_writes':['0x1344 timing32B','0x1370 witness65536B','0x1bb4 unselected Trace6176B'],'pack_VF_sites':['0x1148','0x1178','0x11c4','0x11f4'],'retained_chain':'pack->loop tail indirect jump->0xe34 increment->0xe38 V_MTE3 set->0xe48 wait->0xe4c MTE3_V set; last token takes0xe58/0xe64 to0x124c; eight slot waits0x1274..0x12b8 thenMTE3_S0x12c4/0x12cc thenSYS_CNT0x12d0','jump_semantics':'inferred_PC_plus_signed48_word_offset_times4','witness_after_end':True,'UB_bytes':130592,'correctness_scope':'Only final8tokens120..127, q/scales and all7680logical payload bytes;8192 gap/padding not fully checked.','ACL_limit':'Includes new65536B witness copyout outside Window; ACL delta vs old is not isolated sending cost.'}
  (R/'assembly-review.json').write_text(json.dumps(review,indent=2));s['assembly_review_passed']=True;s['runs']=[];s['cases']=[];s['clock']={'cycles_per_second':1000000000,'frequency_source':'assumed_product_rule_1GHz'};s['correctness_scope']=review['correctness_scope'];save()
  smooth=G/'smooth.fp32';assert sha(smooth)=='1602201b0fb3597daa5f1be338a3c37cb7320617d98c7f04184465d69414e52e';checker=G/'check_npu_status.py';assert sha(checker)=='7b7b4658bc974bf43b333756a1ac4cf590e73e9fa37139d0de9e59202d96e0b9'
  def idle(name):
   p=subprocess.run(['/usr/bin/python3',str(checker),str(PAIR/'env_list.json'),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=135);(R/(name+'.json')).write_text(p.stdout);s[name+'_exit']=p.returncode;save();assert p.returncode==0 and json.loads(p.stdout)['safe_to_use'],'Pair not confirmed idle '+name
  for kind,flag in [('on','--window-quant-mxfp8'),('off','--window-transfer-mxfp8')]:
   name='nosend-'+kind;work=R/name;work.mkdir();idle('pre-'+name);art=b['artifacts'];args=['timeout','--kill-after=10s','180s',art[0]['path'],art[1]['path'],str(smooth),'8','12',flag];s.update(status='RUNNING',stage=name,last_command=shlex.join(args),experiment_launched=True);save();start=time.monotonic()
   with (R/'logs'/(name+'.stdout')).open('wb') as out,(R/'logs'/(name+'.stderr')).open('wb') as err:p=subprocess.run(['/bin/bash','--noprofile','--norc','-c',native+'exec '+shlex.join(args)],cwd=work,stdout=out,stderr=err,timeout=210)
   stdout=(R/'logs'/(name+'.stdout')).read_text(errors='replace');stderr=(R/'logs'/(name+'.stderr')).read_text(errors='replace');run={'kind':kind,'stage':name,'exit':p.returncode,'wall_seconds':time.monotonic()-start,'command':shlex.join(args),'correctness_passed':False};s['runs'].append(run);save()
   if p.returncode:s['first_errors']=[x[:300] for x in (stderr+'\n'+stdout).splitlines() if re.search(r'error|failed|invalid|mismatch|exception',x,re.I)][:6];save()
   idle('post-'+name);assert p.returncode==0,'Process failed '+name
   assert 'payload_send=off witness=last8_tokens logical_bytes_per_token=7680' in stderr
   assert 'input_buffers=2 mxfp8_only=1 mxfp8_prefetch=1 int8_only=0 int8_version=V0 send_slots=8' in stderr and 'assumed_product_rule_1GHz' in stderr
   label=('mxfp8' if kind=='on' else 'mxfp8_matched_input_transfer')+'_no_payload_send';lines=[x for x in stdout.splitlines() if x.startswith(('mode,tokens,',label+','))];rows=list(csv.DictReader(io.StringIO('\n'.join(lines))));assert len(rows)==1 and rows[0]['mode']==label and int(rows[0]['tokens'])==128 and int(rows[0]['wire_bytes'])==0
   c={'kind':kind,'input_buffers':2,'prefetch':True,**{k:(v if k=='mode' else float(v)) for k,v in rows[0].items()}};assert c['window_cycles_min']>0 and abs(c['window_assumed_us_median']-c['window_cycles_median']/1000)<1e-8
   (work/'raw-host-output.csv').write_text('\n'.join(lines)+'\n');s['cases'].append(c);run['correctness_passed']=True;save()
  assert len(s['runs'])==len(s['cases'])==2 and all(x['correctness_passed'] for x in s['runs']);changes=[]
  for x in s['cases']:
   old=next(y for y in s['baseline_reference']['cases'] if y['kind']==x['kind']);d=x['window_assumed_us_median']-old['window_assumed_us_median'];changes.append({'kind':x['kind'],'baseline_sha':s['baseline_reference']['sha'],'new_sha':s['sha'],'baseline_window_us':old['window_assumed_us_median'],'nosend_window_us':x['window_assumed_us_median'],'new_minus_old_us':d,'new_over_old_minus_one_percent':100*(x['window_assumed_us_median']/old['window_assumed_us_median']-1),'baseline_acl_us':old['acl_total_init_included_us_median'],'nosend_acl_us':x['acl_total_init_included_us_median'],'acl_new_minus_old_us':x['acl_total_init_included_us_median']-old['acl_total_init_included_us_median']})
  a=next(x for x in s['cases'] if x['kind']=='on');z=next(x for x in s['cases'] if x['kind']=='off');oldon=next(x for x in s['baseline_reference']['cases'] if x['kind']=='on');oldoff=next(x for x in s['baseline_reference']['cases'] if x['kind']=='off');s['on_off']={'nosend_delta_us':a['window_assumed_us_median']-z['window_assumed_us_median'],'nosend_delta_per_token_us':(a['window_assumed_us_median']-z['window_assumed_us_median'])/128,'baseline_delta_us':oldon['window_assumed_us_median']-oldoff['window_assumed_us_median']};s['changes']=changes
  for name,rows in [('cases.csv',s['cases']),('comparison.csv',changes),('on-off.csv',[s['on_off']])]:
   with (R/name).open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
  for x in b['artifacts']:assert sha(pathlib.Path(x['path']))==x['sha256']
  for x in s['baseline_reference']['artifacts']:assert sha(pathlib.Path(x['path']))==x['sha256']
  for x in mf['files']:assert sha(source/x['path'])==x['sha256']
  s['limitations']=['Two new NoSend processes128/5warm20; e2 old-send reference not rerun.','Same input/prefetch/quant/pack; remote payload0B inWindow; timing32B pluswitness65536B copyout excluded.','Onlyfinal8tokens120..127 q/scales+7680logical bytes validated; no128alltoken orfull8192gap claim.','SYS_CNT1GHz assumed; rawcycles retained. ACL includes addedwitness, cannotinterpretACLdifference as isolatedsendcost.','No actualpipelineexecutionintervals or exactoverlap/hidingratio.'];s.update(status='PASS',experiment_exit=0);save()
 except Exception as ex:s.update(status='STOPPED',error=type(ex).__name__+': '+str(ex)[:400]);save()
 columns=['kind','window_cycles_median','window_cycles_min','window_cycles_max','window_assumed_us_median','window_assumed_us_min','window_assumed_us_max','acl_total_init_included_us_median','acl_total_init_included_us_min','acl_total_init_included_us_max'];brief={k:s.get(k) for k in ['sha','status','stage','assembly_review_passed','changes','on_off','error','first_errors']};brief.update(case_columns=columns,cases=[[x[k] for k in columns] for x in s.get('cases',[])],process_count=len(s.get('runs',[])),root=str(R),no_compile=True,hccl_repeated=False,trace_run=False);text=json.dumps(brief,separators=(',',':'));assert len(text.encode())<3500;print(text)
 if s['status']=='STOPPED':print(json.dumps({'stage':s.get('stage'),'error':s.get('error'),'first_errors':s.get('first_errors',[])}),file=sys.stderr);raise SystemExit(1)
if __name__=='__main__':main()
