"""Build fixed e2 MXFP8 prefetch after completed INT8, preserving dbef control; no NPU launch."""
import pathlib,json,hashlib,io,tarfile,os,subprocess,shlex,re,time,shutil,sys
NEW='bb50f8db4af3a03bf9f3fa19787761174ba2379f'
ROOT=pathlib.Path('/root/tilexr-build-validation/mxfp8-bidir-bb50f8db4af3-static-v1')
BASE=pathlib.Path('/root/tilexr-build-validation/quant-mte-bdbaf8ceaf49-v1');SOURCE=BASE/'source'
PRIOR=pathlib.Path('/root/tilexr-build-validation/mxfp8-bidir-5401975a34ed-v1')
CONTROL=pathlib.Path('/root/tilexr-build-validation/mxfp8-nopack-380776eb914b-v1')
G=pathlib.Path('/root/tilexr-build-validation/quant-mte-a482452e0d33-gates-v1')
PAIR=pathlib.Path('/root/tilexr-build-validation/quant-mte-59ed61ed374a-pipe-v1/pair8-12-pipe-v1')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def blob(b):return hashlib.sha1(b'blob '+str(len(b)).encode()+b'\0'+b).hexdigest()
def main():
 assert hashlib.sha256(DELTA_ARCHIVE_BYTES).hexdigest()==DELTA_SHA256
 prior_receipt=json.loads((PRIOR/'result.json').read_text());assert prior_receipt['status']=='STOPPED' and prior_receipt['sha']=='5401975a34ed0bcd6ba95900b3b6a5f36ef9351b' and len(prior_receipt.get('runs',[]))==1 and prior_receipt['runs'][0]['status']=='EXITED' and prior_receipt['runs'][0]['exit']==1 and prior_receipt['post-8_exit']==0,'Old failed NPU process must be confirmed exited; never replay'
 ep=pathlib.Path('/root/deepep-build-validation/ep16-341e617c46f8-v1/build-result.json')
 epstate=json.loads(ep.read_text()) if ep.exists() else {'status':'NO_REMOTE_BUILD_RECEIPT','device_launch':False}
 assert not epstate.get('device_launch',False),'EP16 device work may be active; stop and inspect'
 active=[]
 for proc in pathlib.Path('/proc').iterdir():
  if not proc.name.isdigit():continue
  try:
   args=(proc/'cmdline').read_bytes().split(b'\0')
   if any((b'test_ep_low_latency.py' in x or b'/tilexr_quant_mte_ablation' in x) for x in args):active.append(int(proc.name))
  except (FileNotFoundError,PermissionError,ProcessLookupError):pass
 assert not active,'Existing device launcher/process present; no overlap or kill'
 assert not ROOT.exists(),'Inspect existing MX prefetch receipt before replay'
 ROOT.mkdir();(ROOT/'logs').mkdir()
 s={'sha':NEW,'root':str(ROOT),'host':'90.90.93.81','cann_version':'9.3.0','devices':[8,12],'single_sender_aiv':False,'kernel_abi_bytes':64,'legacy_kernel_abi_bytes':40,'status':'PREPARING','experiment_launched':False,'hccl_repeated':False,'device_reset':False,'builds':[],'prior_task_readonly_state':{'ep16_status':epstate.get('status'),'active_device_processes':active}}
 def save():(ROOT/'result.json').write_text(json.dumps(s,indent=2))
 save()
 native='set -eo pipefail\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nunset ASCEND_RT_VISIBLE_DEVICES ASCEND_VISIBLE_DEVICES NPU_VISIBLE_DEVICES ASCEND_DEVICE_ID TILEXR_TRACE_CYCLES_PER_SECOND\n'
 prefix=native+'export TILEXR_CANN_HOME='+shlex.quote(str(BASE/'cann-view'))+'\nexport ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.3.0\nsource scripts/common_env.sh\n'
 def logged(stage,args,timeout,prefix=prefix):
  s.update(stage=stage,last_command=shlex.join(args));save();start=time.monotonic()
  with (ROOT/'logs'/(stage+'.stdout')).open('wb') as out,(ROOT/'logs'/(stage+'.stderr')).open('wb') as err:p=subprocess.run(['/bin/bash','--noprofile','--norc','-c',prefix+'exec '+shlex.join(args)],cwd=SOURCE,stdout=out,stderr=err,timeout=timeout)
  text=(ROOT/'logs'/(stage+'.stdout')).read_text(errors='replace');errors=(ROOT/'logs'/(stage+'.stderr')).read_text(errors='replace');s[stage+'_exit']=p.returncode;s[stage+'_wall_seconds']=time.monotonic()-start
  if p.returncode:s['first_errors']=[x[:350] for x in (errors+'\n'+text).splitlines() if re.search(r'error:|failed|undefined reference|CMake Error|invalid|fatal',x,re.I)][:7]
  save();assert p.returncode==0,'Build stage failed: '+stage
  return text
 try:
  prior=json.loads((PRIOR/'result.json').read_text());assert prior==prior_receipt
  s['no_device_probe']=True;s['scope']='STATIC_BUILD_AND_ASSEMBLY_REVIEW_ONLY_NO_NPU_AUTHORIZATION'
  control=json.loads((CONTROL/'result.json').read_text());assert control['sha']=='380776eb914bfc3207ec873b9516b784188acc3b' and control['status']=='PASS'
  baseline=next(x for x in control['builds'] if x['input_buffers']==2);cached=SOURCE/'build-mxfp8-bidir-622c';assert (cached/'CMakeCache.txt').exists();s['cached_configuration_source']=str(cached);shutil.copy2(PRIOR/'result.json',ROOT/'5401-failed-n8-receipt.json');s['incremental_recovery_from']='5401975 successful build / failed N8; no replay'
  for x in baseline['artifacts']:assert sha(pathlib.Path(x['path']))==x['sha256'],'Old dbef control artifact identity changed'
  reference=ROOT/'reference-504e-pack';reference.mkdir();shutil.copy2(CONTROL/'result.json',reference/'result.json');shutil.copy2(CONTROL/'source-delta-manifest.json',reference/'source-delta-manifest.json');s['baseline_reference']={'sha':control['sha'],'artifacts':baseline['artifacts'],'cases':[x for x in control['cases'] if x['input_buffers']==2],'not_remeasured':True}
  preserved=PRIOR/'preserved-5401-artifacts-before-bb50';preserved.mkdir(exist_ok=False);archived=[]
  for x in prior['builds'][0]['artifacts']:
   f=pathlib.Path(x['path']);assert sha(f)==x['sha256'],'Old540 artifact changed before preservation'
   target=preserved/f.name;shutil.copy2(f,target);assert sha(target)==x['sha256'];archived.append({**x,'preserved_path':str(target)})
  preservation={'sha':prior['sha'],'source_result_unchanged_sha256':sha(PRIOR/'result.json'),'artifacts':archived,'failure_files_untouched':True}
  (ROOT/'5401-artifact-preservation.json').write_text(json.dumps(preservation,indent=2));(preserved/'manifest.json').write_text(json.dumps(preservation,indent=2))
  oldmf=json.loads((PRIOR/'source-delta-manifest.json').read_text())
  for x in oldmf['files']:assert sha(SOURCE/x['path'])==x['sha256'],'Cached source differs '+x['path']
  qual=json.loads((PAIR/'result.json').read_text())['hccl_qualification'];assert qual['exit']==0 and qual['devices']==[8,12];s['reused_subset_hccl']=str(PAIR/'result.json')
  assert sha(G/'smooth.fp32')=='1602201b0fb3597daa5f1be338a3c37cb7320617d98c7f04184465d69414e52e';shutil.copy2(G/'smooth.metadata.json',ROOT/'smooth.metadata.json')
  with tarfile.open(fileobj=io.BytesIO(DELTA_ARCHIVE_BYTES),mode='r:gz') as tar:
   mf=json.load(tar.extractfile('manifest.json'));assert mf['sha']==NEW and mf['dependency_pins_unchanged'] and len(mf['files'])==13
   for x in mf['base_files']:
    f=SOURCE/x['path'];b=os.readlink(f).encode() if f.is_symlink() else f.read_bytes();assert blob(b)==x['blob'],'Base mismatch '+x['path']
   for x in mf['files']:
    b=tar.extractfile('source/'+x['path']).read();assert blob(b)==x['new_blob'] and hashlib.sha256(b).hexdigest()==x['sha256']
    f=SOURCE/x['path'];back=ROOT/'previous-source'/x['path'];back.parent.mkdir(parents=True,exist_ok=True)
    if f.exists():shutil.copy2(f,back)
    dest=ROOT/'exact-candidate-files'/x['path'];dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(b)
    if not f.exists() or f.read_bytes()!=b:f.write_bytes(b)
   (ROOT/'source-delta-manifest.json').write_text(json.dumps(mf,indent=2))
  cache=(cached/'CMakeCache.txt').read_text();(ROOT/'cached-CMakeCache.txt').write_text(cache)
  seed=[];excluded=[]
  for line in cache.splitlines():
   m=re.match(r'([^/#][^:]*):(BOOL|STRING|PATH|FILEPATH)=(.*)',line)
   if not m:continue
   key,typ,val=m.groups()
   if str(cached) in val or key.endswith(('_BINARY_DIR','_SOURCE_DIR')):excluded.append(key);continue
   assert ']==]' not in val;seed.append('set('+key+' [==['+val+']==] CACHE '+typ+' "Inherited cached setting" FORCE)')
  seedpath=ROOT/'inherited-cache.cmake';seedpath.write_text('\n'.join(seed)+'\n');s['excluded_generated_cache_entries']=excluded
  common=['-DTILEXR_BUILD_EP=ON','-DTILEXR_BUILD_QUANT_MTE_ABLATION=ON','-DTILEXR_ABLATION_MXFP8_ONLY=ON','-DTILEXR_ABLATION_INT8_ONLY=OFF','-DTILEXR_ABLATION_MXFP8_PREFETCH=ON','-DTILEXR_ABLATION_NO_PAYLOAD_SEND=OFF','-DTILEXR_ABLATION_NO_PACK=OFF','-DTILEXR_ABLATION_BIDIRECTIONAL=ON','-DTILEXR_ABLATION_SEND_SLOTS=8','-DTILEXR_ABLATION_INT8_VECTOR_SCALE=OFF','-DFETCHCONTENT_FULLY_DISCONNECTED=ON']
  for n in [2]:
   build=SOURCE/'build-mxfp8-bidir-622c';assert build==cached and build.exists(),'Pinned failed cache missing'
   logged('configure-n'+str(n),['cmake','-S',str(SOURCE),'-B',str(build),'-C',str(seedpath),*common,'-DTILEXR_ABLATION_INPUT_BUFFERS='+str(n)],180)
   logged('build-n'+str(n),['cmake','--build',str(build),'--target','tilexr_quant_mte_ablation','-j8'],720)
   prov=ROOT/('n'+str(n));prov.mkdir();shutil.copy2(build/'CMakeCache.txt',prov/'CMakeCache.txt')
   ff=[f for f in build.rglob('flags.make') if 'tilexr_quant_mte_ablation.dir' in str(f) or 'tilexr_ep_quant_mte_ablation' in str(f)];assert any('tilexr_quant_mte_ablation.dir' in str(f) for f in ff) and any('tilexr_ep_quant_mte_ablation' in str(f) for f in ff)
   definitions=['TILEXR_ABLATION_INPUT_BUFFERS='+str(n),'TILEXR_ABLATION_MXFP8_ONLY=1','TILEXR_ABLATION_INT8_ONLY=0','TILEXR_ABLATION_MXFP8_PREFETCH=1','TILEXR_ABLATION_NO_PAYLOAD_SEND=0','TILEXR_ABLATION_NO_PACK=0','TILEXR_ABLATION_BIDIRECTIONAL=1','TILEXR_ABLATION_SEND_SLOTS=8','TILEXR_ABLATION_INT8_VECTOR_SCALE=0']
   for f in ff:
    assert all(d in f.read_text() for d in definitions),'Host/kernel macros mismatch';shutil.copy2(f,prov/(f.parent.name+'.flags.make'))
   binary=build/'src/ep/tilexr_quant_mte_ablation';kernel=binary.with_name('tilexr_ep_quant_mte_ablation.o');lib=build/'src/comm/libtile-comm.so'
   text=logged('ldd-n'+str(n),['ldd',str(binary)],30,native);match=re.search(r'libtile-comm\.so\s+=>\s+(\S+)',text);assert match and pathlib.Path(match[1]).resolve()==lib.resolve()
   shutil.copy2(build/'src/ep/CMakeFiles/tilexr_quant_mte_ablation.dir/link.txt',prov/'link.txt')
   asm=logged('objdump-n'+str(n),['/usr/local/Ascend/cann-9.3.0/x86_64-linux/ccec_compiler/bin/llvm-objdump','-d',str(kernel)],90,native);(prov/'kernel.disassembly.txt').write_text(asm)
   items=[];sym='';functions=[]
   for line in asm.splitlines():
    m=re.match(r'^\s*([0-9a-f]+) <(.+)>:$',line)
    if m:sym=m[2];functions.append(sym);continue
    m=re.match(r'\s*([0-9a-f]+):\s+[0-9a-f]+\s+(.+)',line)
    if m:items.append({'pc':hex(int(m[1],16)),'instruction':m[2].strip(),'symbol':sym})
   sender=[x for x in items if x['symbol']=='tilexr_ep_quant_mte_ablation$local'];focus=[]
   for i,x in enumerate(sender):
    if re.search(r'SYS_CNT|GET_BUF|RLS_BUF|MOV_OUT_TO_UB|MOV_UB_TO_OUT',x['instruction']):focus.append({'at':x['pc'],'context':sender[max(0,i-5):i+5]})
   inventory={'functions':functions,'events':[x for x in sender if re.search(r'SET_FLAG|WAIT_FLAG|\bBAR\.',x['instruction'])],'queue_counter_and_dma_focus':focus,'sender_instruction_count':len(sender)};(prov/'assembly-inventory.json').write_text(json.dumps(inventory,indent=2))
   s['builds'].append({'input_buffers':n,'mxfp8_only':True,'mxfp8_prefetch':True,'no_payload_send':False,'no_pack':False,'bidirectional':True,'int8_only':False,'send_slots':8,'int8_version':'V0','build_dir':str(build),'window_requested_ub_bytes':7168*(2*n+4)+7680+8192*8+64,'host_kernel_flags_verified':True,'artifacts':[{'path':str(f),'bytes':f.stat().st_size,'sha256':sha(f)} for f in [binary,kernel,lib]],'disassembly_sha256':sha(prov/'kernel.disassembly.txt'),'sender_instructions':len(sender),'focus_file':str(prov/'assembly-inventory.json')});save()
  s['baseline_reference']['window_requested_ub_bytes']=130592
  s['study']={'aiv_per_rank':[8,16,32],'batch_size_input':True,'ranks':2,'cases':['A_transfer','B_quant_send','C_quant_pack'],'new_processes_authorized':0,'scope':'build/static only','kernel_symbol':'tilexr_ep_quant_mte_bidirectional_batch'}
  s.update(status='BUILT_NEEDS_ASSEMBLY_REVIEW',common_config_verified=True);save()
 except Exception as ex:s.update(status='STOPPED',error=type(ex).__name__+': '+str(ex)[:400]);save()
 brief={k:s[k] for k in ['sha','root','status','experiment_launched','builds']};brief.update(error=s.get('error',''),first_errors=s.get('first_errors',[]),stage=s.get('stage'),common_config_verified=s.get('common_config_verified',False));encoded=json.dumps(brief);assert len(encoded.encode())<3500;print(encoded)
 if s['status']=='STOPPED':
  print(json.dumps({'stage':s.get('stage'),'error':s.get('error'),'first_errors':s.get('first_errors',[])}),file=sys.stderr);raise SystemExit(1)
if __name__=='__main__':main()
