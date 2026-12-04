"""Publish an exact nine-file delta, build quant-only, retain disassembly; no NPU."""
import pathlib,subprocess,hashlib,tarfile,io,json,os,shutil,shlex,time,re
NEW='d852d9c8bdca44f57d61de09c3ac62fa353209dd'
BASE=pathlib.Path('/root/tilexr-build-validation/quant-mte-bdbaf8ceaf49-v1')
ROOT=pathlib.Path('/root/tilexr-build-validation/quant-only-d852d9c8bdca-v1')

def blob(b):return hashlib.sha1(b'blob '+str(len(b)).encode()+b'\0'+b).hexdigest()
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
 ROOT.mkdir(exist_ok=False);state={'sha':NEW,'root':str(ROOT),'host':'90.90.93.81','cann_version':'9.3.0','devices':[8],'single_aiv':True,'kernel_abi_bytes':40,'timing_bytes':32,'iterations':1000,'int8_version':'V0','status':'PREPARING','experiment_launched':False,'hccl_run':False,'pmu_run':False}
 def save(): (ROOT/'result.json').write_text(json.dumps(state,indent=2))
 native='set -eo pipefail\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nunset ASCEND_RT_VISIBLE_DEVICES\n'
 source=BASE/'source';build=source/'build-quant-only-d852'
 def logged(stage,args,timeout,prefix=native):
  state.update(stage=stage,last_command=shlex.join(args));save();start=time.monotonic();logs=ROOT/'logs';logs.mkdir(exist_ok=True)
  with (logs/(stage+'.stdout')).open('wb') as out,(logs/(stage+'.stderr')).open('wb') as err:
   r=subprocess.run(['/bin/bash','--noprofile','--norc','-c',prefix+'exec '+shlex.join(args)],cwd=source,stdout=out,stderr=err,timeout=timeout)
  stdout=(logs/(stage+'.stdout')).read_text(errors='replace');stderr=(logs/(stage+'.stderr')).read_text(errors='replace')
  state[stage+'_exit']=r.returncode;state[stage+'_wall_seconds']=time.monotonic()-start
  if r.returncode:state['first_errors']=[x[:550] for x in (stderr+'\n'+stdout).splitlines() if re.search(r'error:|failed|undefined reference|CMake Error|invalid',x,re.I)][:12]
  save();return r.returncode,stdout,stderr
 try:
  data=DELTA_ARCHIVE_BYTES;assert hashlib.sha256(data).hexdigest()==DELTA_SHA256
  with tarfile.open(fileobj=io.BytesIO(data),mode='r:gz') as tar:
   m=json.load(tar.extractfile('manifest.json'));assert m['sha']==NEW and m['dependency_pins_unchanged'] and len(m['files'])==9
   assert m['source_base_sha']=='a482452e0d3374bf935cb5786ac04123d7547e23'
   for item in m['base_files']:
    f=source/item['path'];content=os.readlink(f).encode() if f.is_symlink() else f.read_bytes();assert blob(content)==item['blob'],'Outside experiment source mismatch: '+item['path']
   for item in m['files']:
    rel=pathlib.PurePosixPath(item['path']);assert not rel.is_absolute() and '..' not in rel.parts
    content=tar.extractfile('source/'+item['path']).read();assert blob(content)==item['new_blob'] and hashlib.sha256(content).hexdigest()==item['sha256']
    dest=source/item['path'];snapshot=ROOT/'exact-candidate-files'/item['path'];snapshot.parent.mkdir(parents=True,exist_ok=True);snapshot.write_bytes(content)
    if dest.exists():
     backup=ROOT/'previous-source'/item['path'];backup.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(dest,backup)
    if not dest.exists() or dest.read_bytes()!=content:
     tmp=dest.with_name(dest.name+'.published-candidate.tmp');tmp.write_bytes(content);os.replace(tmp,dest)
   (ROOT/'source-delta-manifest.json').write_text(json.dumps(m,indent=2));state['source_composition']={'base_sha':m['source_base_sha'],'override_sha':NEW,'base_files_verified':len(m['base_files']),'published_files':[x['path'] for x in m['files']],'full_git_checkout_claimed':False};save()
  assert not build.exists(),'Unexpected existing build; inspect before resume'
  prefix=native+'export TILEXR_CANN_HOME='+shlex.quote(str(BASE/'cann-view'))+'\nexport ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.3.0\nsource scripts/common_env.sh\n'
  rc,out,err=logged('configure',['cmake','-S',str(source),'-B',str(build),'-DTILEXR_BUILD_EP=ON','-DTILEXR_BUILD_QUANT_MTE_ABLATION=ON','-DTILEXR_ABLATION_SEND_SLOTS=8','-DTILEXR_ABLATION_INT8_VECTOR_SCALE=OFF'],180,prefix);assert rc==0,'CANN configure failure'
  rc,out,err=logged('build',['cmake','--build',str(build),'--target','tilexr_quant_only','-j8'],720,prefix);assert rc==0,'CANN quant-only build failure'
  binary=build/'src/ep/tilexr_quant_only';kernel=binary.with_name('tilexr_ep_quant_only.o')
  flags=[f for f in build.rglob('flags.make') if 'tilexr_ep_quant_only' in str(f)];assert flags and all('TILEXR_ABLATION_INT8_VECTOR_SCALE=0' in f.read_text() for f in flags),'V0 kernel definition mismatch'
  rc,out,err=logged('ldd',['ldd',str(binary)],25);assert rc==0 and 'libtile-comm' not in out,'Unexpected communication dependency'
  assert 'tile-comm' not in (build/'src/ep/CMakeFiles/tilexr_quant_only.dir/link.txt').read_text()
  state['build_dir']=str(build);state['artifacts']=[{'path':str(f),'bytes':f.stat().st_size,'sha256':sha(f)} for f in [binary,kernel]];state['no_tilexr_comm_link_verified']=True
  tools=[]
  for directory in [pathlib.Path('/usr/local/Ascend/cann-9.3.0/compiler/ccec_compiler/bin'),pathlib.Path('/usr/local/Ascend/cann-9.3.0/x86_64-linux/ccec_compiler/bin'),pathlib.Path('/usr/local/Ascend/cann-9.3.0/tools/ccec_compiler/bin')]:
   for name in ['llvm-objdump','objdump']:
    f=directory/name
    if f.is_file():tools.append(f)
  if not tools:
   for directory in [pathlib.Path('/usr/local/Ascend/cann-9.3.0/compiler'),pathlib.Path('/usr/local/Ascend/cann-9.3.0/x86_64-linux')]:
    if directory.exists():tools.extend(directory.rglob('llvm-objdump'))
  assert tools,'Installed Ascend objdump not found; build retained, no launch'
  objdump=tools[0];state['objdump']={'path':str(objdump),'sha256':sha(objdump)}
  rc,out,err=logged('objdump',[str(objdump),'-d',str(kernel)],90);assert rc==0,'Objdump failure'
  (ROOT/'kernel.disassembly.txt').write_text(out);state['disassembly_sha256']=sha(ROOT/'kernel.disassembly.txt')
  lines=out.splitlines();hits=[i for i,x in enumerate(lines) if re.search(r'SYS_CNT|#1000\b|#0x3e8\b|\b0x3e8\b|\bLOOP\b|S\.V|V\.S|PIPE_BARRIER|BAR\.ALL',x,re.I)]
  state['assembly_candidates']=[{'line':i+1,'snippet':lines[max(0,i-3):i+5]} for i in hits[:25]]
  state.update(status='BUILT_NEEDS_ASSEMBLY_REVIEW',build_passed=True);save()
 except Exception as ex:
  state.update(status='STOPPED',error=type(ex).__name__+': '+str(ex)[:500]);save()
 print(json.dumps(state))
if __name__=='__main__':main()
