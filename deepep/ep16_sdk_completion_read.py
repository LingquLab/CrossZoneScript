"""Read official result aggregation and installed block-sync definitions without NPU work."""
import json,pathlib,subprocess
root=pathlib.Path(r'D:\7_server_check\crose-zone\TileXR-UBX-d54f5ef206e8')
work=pathlib.Path.cwd()/'ep16-sdk-completion-read';work.mkdir()
source=r'''
import json,pathlib,re
def emit(x):print(json.dumps(x))
test=pathlib.Path('/usr/local/Ascend/cann-9.3.0/tools/hccl_test')
count=0
for p in sorted(test.rglob('*.cc')):
 if p.stat().st_size>200000:continue
 lines=p.read_text(errors='replace').splitlines()
 for i,line in enumerate(lines):
  if any(t in line for t in ('check_result:', 'MPI_Allreduce','MPI_Reduce','check_result_all','check_result !=','check_buf_result(')):
   emit({'category':'official_check','file':str(p),'line':i+1,'context':lines[max(0,i-3):i+6]});count+=1
   if count>=16:break
 if count>=16:break
inc=pathlib.Path('/usr/local/Ascend/cann-9.3.0/x86_64-linux/asc/include')
count=0
for p in sorted(inc.rglob('*block_sync*.h')):
 if '/impl/' not in str(p) or p.stat().st_size>250000:continue
 lines=p.read_text(errors='replace').splitlines()
 for i,line in enumerate(lines):
  if any(t in line for t in ('void SyncAll(', 'void SyncAllImpl(', 'void SyncAll(){', 'void SyncAll()','SyncAllImpl<')):
   emit({'category':'sync_impl','file':str(p),'line':i+1,'context':lines[max(0,i-1):i+8]});count+=1
   if count>=10:break
 if count>=10:break
emit({'category':'sync_impl_count','count':count})
'''
script="set -eu\n/usr/bin/python3 - <<'EP16_SDK_READ'\n"+source+'\nEP16_SDK_READ\n'
argv=['cmd.exe','/d','/c',str(root/'tssh/tssh.cmd'),'-C','ep16compile','-c','ep16-recompile-93ae1be5cb0f/clusters.json','-I','--timeout','40','--','bash','-s']
r=subprocess.run(argv,input=script.encode(),capture_output=True,timeout=70)
(work/'read.stdout').write_bytes(r.stdout);(work/'read.stderr').write_bytes(r.stderr)
print(json.dumps({'exit_code':r.returncode,'output':r.stdout.decode(errors='replace')[-24000:]},ensure_ascii=True),flush=True)
assert r.returncode==0,'SDK read failed; inspect saved output'
