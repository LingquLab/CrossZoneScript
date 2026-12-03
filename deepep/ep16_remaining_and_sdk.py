"""Qualify only the untested four-device group and read focused installed SDK evidence."""
import json,pathlib,subprocess
root=pathlib.Path(r'D:\7_server_check\crose-zone\TileXR-UBX-d54f5ef206e8')
work=pathlib.Path.cwd()/'ep16-official-remaining-sdk';work.mkdir()
query=r'''
import json,pathlib,re
def emit(x):print(json.dumps(x),flush=True)
test=pathlib.Path('/usr/local/Ascend/cann-9.3.0/tools/hccl_test')
count=0
for p in sorted(test.rglob('*')):
 if not p.is_file() or p.suffix not in ('.h','.cc','.cpp') or p.stat().st_size>250000:continue
 lines=p.read_text(errors='replace').splitlines()
 for i,line in enumerate(lines):
  if re.search(r'MPI_(Allreduce|Reduce)|check_result:|check_result_all|global.*check',line):
   emit({'category':'check_aggregation','file':str(p),'line':i+1,'context':lines[max(0,i-3):i+6]});count+=1
   if count>=12:break
 if count>=12:break
inc=pathlib.Path('/usr/local/Ascend/cann-9.3.0/x86_64-linux/asc/impl')
count=0
for p in sorted(inc.rglob('*block_sync*.h')):
 if p.stat().st_size>250000:continue
 lines=p.read_text(errors='replace').splitlines()
 for i,line in enumerate(lines):
  if re.search(r'void SyncAll|SyncAllImpl|sync_all\(|ffts',line):
   emit({'category':'sync_implementation','file':str(p),'line':i+1,'context':lines[max(0,i-1):i+8]});count+=1
   if count>=12:break
 if count>=12:break
emit({'category':'sync_count','count':count})
'''
qualification=pathlib.Path(__file__).with_name('ep16_official_qualification_remote.py').read_text()
script="set -eu\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1\n/usr/bin/python3 - <<'SDK_READ'\n"+query+"\nSDK_READ\n/usr/bin/python3 - '[[0,4,8,12]]' <<'QUALIFICATION'\n"+qualification+'\nQUALIFICATION\n'
argv=['cmd.exe','/d','/c',str(root/'tssh/tssh.cmd'),'-C','ep16compile','-c','ep16-recompile-93ae1be5cb0f/clusters.json','-I','--timeout','350','--','bash','-s']
r=subprocess.run(argv,input=script.encode(),capture_output=True,timeout=380)
(work/'run.stdout').write_bytes(r.stdout);(work/'run.stderr').write_bytes(r.stderr)
print(json.dumps({'exit_code':r.returncode,'output':r.stdout.decode(errors='replace')[-30000:]},ensure_ascii=True),flush=True)
assert r.returncode==0,'remaining phase failed; inspect retained effects without replaying either group'
