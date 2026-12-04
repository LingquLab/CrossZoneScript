"""Validate prefetch generated scheduling, then two authorized Window processes only."""
import pathlib,json,hashlib,re,subprocess,shlex,time,csv,io,sys,shutil
R=pathlib.Path('/root/tilexr-build-validation/mxfp8-nopack-380776eb914b-v1');G=pathlib.Path('/root/tilexr-build-validation/quant-mte-a482452e0d33-gates-v1');PAIR=pathlib.Path('/root/tilexr-build-validation/quant-mte-59ed61ed374a-pipe-v1/pair8-12-pipe-v1')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
 s=json.loads((R/'result.json').read_text());assert s['sha']=='380776eb914bfc3207ec873b9516b784188acc3b' and not s['experiment_launched'] and not s.get('runs'),'Inspect receipt; unknown or launched work must never replay'
 assert s['status']=='BUILT_NEEDS_ASSEMBLY_REVIEW'
 if not (R/'build-result.before-measure.json').exists():shutil.copy2(R/'result.json',R/'build-result.before-measure.json')
 def save():(R/'result.json').write_text(json.dumps(s,indent=2))
 native='set -eo pipefail\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nunset ASCEND_RT_VISIBLE_DEVICES ASCEND_VISIBLE_DEVICES NPU_VISIBLE_DEVICES ASCEND_DEVICE_ID TILEXR_TRACE_CYCLES_PER_SECOND\n'
 try:
  b=s['builds'][0];assert b['input_buffers']==2 and b['mxfp8_prefetch'] and b['window_requested_ub_bytes']==130592;source=pathlib.Path(b['build_dir']).parent;mf=json.loads((R/'source-delta-manifest.json').read_text())
  for x in mf['files']:assert sha(source/x['path'])==x['sha256']
  for x in b['artifacts']:assert sha(pathlib.Path(x['path']))==x['sha256']
  for f in (R/'n2').glob('*.flags.make'):assert all(d in f.read_text() for d in ['TILEXR_ABLATION_INPUT_BUFFERS=2','TILEXR_ABLATION_MXFP8_ONLY=1','TILEXR_ABLATION_INT8_ONLY=0','TILEXR_ABLATION_MXFP8_PREFETCH=1','TILEXR_ABLATION_SEND_SLOTS=8','TILEXR_ABLATION_INT8_VECTOR_SCALE=0'])
  assert b['no_payload_send'] and b['no_pack']
  for f in (R/'n2').glob('*.flags.make'):assert all(t in f.read_text() for t in ['TILEXR_ABLATION_NO_PAYLOAD_SEND=1','TILEXR_ABLATION_NO_PACK=1'])
  detail=json.loads((R/'nopack-static-focus.json').read_text());assert all(x[2] for x in detail['quant_bodies_equal_504e']);assert [x['role'] for x in detail['window_VFs']]==['ComputeMaxExp','ComputeScale','ComputeFp8Data']
  asm=R/'n2/kernel.disassembly.txt';assert sha(asm)==b['disassembly_sha256'];ins={};sym=''
  for line in asm.read_text().splitlines():
   m=re.match(r'^\s*([0-9a-f]+) <(.+)>:$',line)
   if m:sym=m[2];continue
   m=re.match(r'\s*([0-9a-f]+):\s+[0-9a-f]+\s+(.+)',line)
   if m and sym=='tilexr_ep_quant_mte_ablation$local':ins[int(m[1],16)]=re.sub(r'\s+',' ',re.sub(r'<[^>]*>','',m[2])).strip()
  required={0x54:'LDP.b32 X3, X2, [X0], #24',0x2d8:'SUBI X2, X2, #4',0xdd4:'MOVI X14, #0',0xddc:'MOVI X19, #2',0xde0:'MOVI X27, #1',0xdf0:'MOVI X8, #0',0xe10:'ADDI X8, X8, #1',0xe18:'CMP.EQ.s64 X8, X3',0xe28:'JUMPCI #3632',0xe30:'MOVI X0, #195',0xe3c:'JUMP X0',0xea4:'ADDI X24, X8, #1',0xeb0:'CMP.GE.u64 X10, X3',0xfd8:'ZEROEXT.u32 X1, X2',0xfdc:'CMP.GT.u64 X1, X27',0xfe8:'JUMPCI #4272'}
  for pc,x in required.items():assert ins[pc]==x,hex(pc)+':'+ins.get(pc,'missing')
  for pc,t in [(0xe70,'BAR.ALL'),(0xe78,'WAIT_FLAG.MTE2.S'),(0xe84,'WAIT_FLAG.V.S'),(0xe88,'SYS_CNT'),(0x1028,'VF'),(0x1078,'VF'),(0x10a0,'VF'),(0xf5c,'MOV_OUT_TO_UB_ALIGN_V2.b8'),(0xfb8,'MOV_OUT_TO_UB_ALIGN_V2.b16'),(0xe14,'SET_FLAG_V.MTE3'),(0xe20,'WAIT_FLAG.V.MTE3'),(0xe24,'SET_FLAG.MTE3.V'),(0x11c0,'SET_FLAG.MTE3.S'),(0x11c8,'WAIT_FLAG.MTE3.S'),(0x11cc,'SYS_CNT')]:assert t in ins[pc],hex(pc)
  dma=[pc for pc,x in ins.items() if 'MOV_UB_TO_OUT' in x];assert dma==[0x1244,0x12ac,0x19c0]
  assert 0x10f4+(65346-65536)*4==0xdfc and 0x1114+(65343-65536)*4==0xe10 and 0x1144+(65331-65536)*4==0xe10 and 0xe3c+195*4==0x1148
  # Quant dispatch reads mode only, not final-token predicate. The loop bound still comes from Args.tokens.
  writes=lambda x,r:bool(re.match(r'^(?!ST|CMP|JUMP|SET_FLAG|WAIT_FLAG|PUSH|RLS|VF)[A-Z][^ ]* '+r+r'(?:,|$)',x))
  assert not any(writes(x,'X2') or writes(x,'X3') for pc,x in ins.items() if 0xe40<=pc<0x1148),'Unexpected mode/token-bound mutation'
  post=[(pc,x) for pc,x in ins.items() if 0x12ac<pc<0x1360];wait=next(pc for pc,x in post if x.startswith('WAIT_FLAG.MTE3.S'));free=next(pc for pc,x in post if x.startswith('GET_BUF_V '));assert wait<free,'Held OFF input freed before witness completion'
  review={'sha':s['sha'],'status':'PASS_FOR_TWO_WINDOW_PROCESSES','quant_bodies_equal_504e':detail['quant_bodies_equal_504e'],'window_begin':'0xe88','window_end':'0x11cc','loop_remote_payload_dma_count':0,'loop_pack_VF_count':0,'window_quant_VFs':detail['window_VFs'],'loop_proof':'Args.tokens loaded X3@54;X8=0@df0;DeQue e4c/e54 each iteration;next=X8+1@ea4, next<N guard@eb0 retains14336B MTE2 f5c/fb8;logicalmode=rawmode-4@2d8 unchanged;fdc comparesmode>1,ONmode0 falls toall3VFs1028/1078/10a0 eachiteration;tail indirectjumps returndfc/e10;incremente10;exit e18 X8==N thene30/e3c->1148. N128 therefore128input/quant iterations, notlasttokenonly.','retained_event_chain':'Each iteratione14 V_MTE3set/e20wait/e24 MTE3_Vset;lastiterationtakessamechain thenfinal8slotwaits1170..11b4;MTE3_S11c0/11c8 beforeSYS_CNT11cc.','jump_semantics':'inferred_PC_plus_signed48_word_offset_times4','outside_window_GM_writes':['1244 timing32B','12ac flatwitness7680B','19c0 unselectedTrace6176B'],'held_OFF_input_release_after_witness':{'MTE3_S_wait':hex(wait),'queue_free_GET':hex(free)},'UB_bytes':130592,'correctness_scope':'Onlylasttoken127:flat7680logicalpayloadbytes and q/scales;notlast8,notall128,not8192gaps.','ACL_limit':'Includes7680B witnesscopyout; oldNoSendincludes65536B,ACLdifferenceisnotpackcost.'}
  (R/'assembly-review.json').write_text(json.dumps(review,indent=2));s['assembly_review_passed']=True;s['runs']=[];s['cases']=[];s['clock']={'cycles_per_second':1000000000,'frequency_source':'assumed_product_rule_1GHz'};s['correctness_scope']=review['correctness_scope'];save()
  smooth=G/'smooth.fp32';assert sha(smooth)=='1602201b0fb3597daa5f1be338a3c37cb7320617d98c7f04184465d69414e52e';checker=G/'check_npu_status.py';assert sha(checker)=='7b7b4658bc974bf43b333756a1ac4cf590e73e9fa37139d0de9e59202d96e0b9'
  def idle(name):
   p=subprocess.run(['/usr/bin/python3',str(checker),str(PAIR/'env_list.json'),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=135);(R/(name+'.json')).write_text(p.stdout);s[name+'_exit']=p.returncode;save();assert p.returncode==0 and json.loads(p.stdout)['safe_to_use'],'Pair not confirmed idle '+name
  for kind,flag in [('on','--window-quant-mxfp8'),('off','--window-transfer-mxfp8')]:
   name='nopack-'+kind;work=R/name;work.mkdir();idle('pre-'+name);art=b['artifacts'];args=['timeout','--kill-after=10s','180s',art[0]['path'],art[1]['path'],str(smooth),'8','12',flag];s.update(status='RUNNING',stage=name,last_command=shlex.join(args),experiment_launched=True);save();start=time.monotonic()
   with (R/'logs'/(name+'.stdout')).open('wb') as out,(R/'logs'/(name+'.stderr')).open('wb') as err:p=subprocess.run(['/bin/bash','--noprofile','--norc','-c',native+'exec '+shlex.join(args)],cwd=work,stdout=out,stderr=err,timeout=210)
   stdout=(R/'logs'/(name+'.stdout')).read_text(errors='replace');stderr=(R/'logs'/(name+'.stderr')).read_text(errors='replace');run={'kind':kind,'stage':name,'exit':p.returncode,'wall_seconds':time.monotonic()-start,'command':shlex.join(args),'correctness_passed':False};s['runs'].append(run);save()
   if p.returncode:s['first_errors']=[x[:300] for x in (stderr+'\n'+stdout).splitlines() if re.search(r'error|failed|invalid|mismatch|exception',x,re.I)][:6];save()
   idle('post-'+name);assert p.returncode==0,'Process failed '+name
   assert 'payload_send=off' in stderr and '7680' in stderr
   assert 'input_buffers=2 mxfp8_only=1 mxfp8_prefetch=1 int8_only=0 int8_version=V0 send_slots=8' in stderr and 'assumed_product_rule_1GHz' in stderr
   label=('mxfp8' if kind=='on' else 'mxfp8_matched_input_transfer')+'_no_payload_send_no_pack';lines=[x for x in stdout.splitlines() if x.startswith(('mode,tokens,',label+','))];rows=list(csv.DictReader(io.StringIO('\n'.join(lines))));assert len(rows)==1 and rows[0]['mode']==label and int(rows[0]['tokens'])==128 and int(rows[0]['wire_bytes'])==0
   c={'kind':kind,'input_buffers':2,'prefetch':True,**{k:(v if k=='mode' else float(v)) for k,v in rows[0].items()}};assert c['window_cycles_min']>0 and abs(c['window_assumed_us_median']-c['window_cycles_median']/1000)<1e-8
   (work/'raw-host-output.csv').write_text('\n'.join(lines)+'\n');s['cases'].append(c);run['correctness_passed']=True;save()
  assert len(s['runs'])==len(s['cases'])==2 and all(x['correctness_passed'] for x in s['runs']);changes=[]
  for x in s['cases']:
   old=next(y for y in s['baseline_reference']['cases'] if y['kind']==x['kind']);d=x['window_assumed_us_median']-old['window_assumed_us_median'];changes.append({'kind':x['kind'],'baseline_sha':s['baseline_reference']['sha'],'new_sha':s['sha'],'baseline_window_us':old['window_assumed_us_median'],'nopack_window_us':x['window_assumed_us_median'],'new_minus_old_us':d,'new_over_old_minus_one_percent':100*(x['window_assumed_us_median']/old['window_assumed_us_median']-1),'baseline_acl_us':old['acl_total_init_included_us_median'],'nopack_acl_us':x['acl_total_init_included_us_median'],'acl_new_minus_old_us':x['acl_total_init_included_us_median']-old['acl_total_init_included_us_median']})
  a=next(x for x in s['cases'] if x['kind']=='on');z=next(x for x in s['cases'] if x['kind']=='off');oldon=next(x for x in s['baseline_reference']['cases'] if x['kind']=='on');oldoff=next(x for x in s['baseline_reference']['cases'] if x['kind']=='off');s['on_off']={'nopack_delta_us':a['window_assumed_us_median']-z['window_assumed_us_median'],'nopack_delta_per_token_us':(a['window_assumed_us_median']-z['window_assumed_us_median'])/128,'baseline_delta_us':oldon['window_assumed_us_median']-oldoff['window_assumed_us_median']};s['changes']=changes
  for name,rows in [('cases.csv',s['cases']),('comparison.csv',changes),('on-off.csv',[s['on_off']])]:
   with (R/name).open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
  for x in b['artifacts']:assert sha(pathlib.Path(x['path']))==x['sha256']
  for x in s['baseline_reference']['artifacts']:assert sha(pathlib.Path(x['path']))==x['sha256']
  for x in mf['files']:assert sha(source/x['path'])==x['sha256']
  s['limitations']=['Two newNoPack128/5warm20 processes;504eNoSendoldreference notrerun.','Input/prefetch/quant/slot events retained,pack andremote payloadremoved;timing32B+witness7680B outsidewindow.','Onlylasttoken127 flat7680logicalbytes andq/scales validated,notall128.','1GHzassumed,rawcyclesretained;ACLcopyout differs65536->7680 soACLdelta notpackcost.','OnOffinputdependenciesdiffer;notpurequantcausalcost,nomeasuredhardwareoverlap.'];s.update(status='PASS',experiment_exit=0);save()
 except Exception as ex:s.update(status='STOPPED',error=type(ex).__name__+': '+str(ex)[:400]);save()
 columns=['kind','window_cycles_median','window_cycles_min','window_cycles_max','window_assumed_us_median','window_assumed_us_min','window_assumed_us_max','acl_total_init_included_us_median','acl_total_init_included_us_min','acl_total_init_included_us_max'];brief={k:s.get(k) for k in ['sha','status','stage','assembly_review_passed','changes','on_off','error','first_errors']};brief.update(case_columns=columns,cases=[[x[k] for k in columns] for x in s.get('cases',[])],process_count=len(s.get('runs',[])),root=str(R),no_compile=True,hccl_repeated=False,trace_run=False);text=json.dumps(brief,separators=(',',':'));assert len(text.encode())<3500;print(text)
 if s['status']=='STOPPED':print(json.dumps({'stage':s.get('stage'),'error':s.get('error'),'first_errors':s.get('first_errors',[])}),file=sys.stderr);raise SystemExit(1)
if __name__=='__main__':main()
