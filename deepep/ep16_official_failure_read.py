"""Read the saved official failure, classify it, and collect bounded logs without retrying NPU work."""
import json,pathlib,subprocess
root=pathlib.Path(r'D:\7_server_check\crose-zone\TileXR-UBX-d54f5ef206e8')
work=pathlib.Path.cwd()/'ep16-official-failure-read';work.mkdir()
source=r'''
import hashlib,json,pathlib,re,subprocess
prefix=pathlib.Path('/root/cross-zone/f64d4494-df67-4390-94f1-cee9a1436f69')
directory=prefix/'ep16-official-aiv-qualification-20261203/0-1-2-3'
result=json.loads((directory/'result.json').read_text())
raw=(directory/'rank0.log').read_text()
assert 'HcclGetRootInfo failed' in raw
assessment={'passed':False,'devices':[0,1,2,3],'accelerator':'aiv_only','first_failure':'rank0 HcclGetRootInfo failed','launcher_exit_code':result['exit_code'],'communication_exercised':False,'per_rank_correctness_verified':False,'tilexr_payload_debugging_stopped':True,'other_group':[0,4,8,12],'other_group_tested':False}
(directory/'assessment.json').write_text(json.dumps(assessment))
print(json.dumps({'record':'assessment',**assessment}))
logdir=pathlib.Path('/root/ascend/log/debug/plog')
found=[]
for rank in range(4):
 logfile=directory/('rank%d.log'%rank)
 first=logfile.read_text().splitlines()[0];pid=json.loads(first)['pid']
 for p in sorted(logdir.glob('plog-'+str(pid)+'_*'))[-3:]:
  text=p.read_text(errors='replace')[-200000:]
  errors=[s for s in text.splitlines() if re.search(r'ERROR|HcclGetRootInfo|GetRootInfo|not found|failed',s,re.I)]
  found.append({'rank':rank,'pid':pid,'path':str(p),'bytes':p.stat().st_size,'evidence':[s[:900] for s in errors[:10]]})
print(json.dumps({'record':'matching_plogs','logs':found}))
binary='/usr/local/Ascend/cann-9.3.0/tools/hccl_test/bin/all_reduce_test'
loaded=subprocess.run(['ldd',binary],capture_output=True,text=True,timeout=10)
print(json.dumps({'record':'official_dependencies','exit_code':loaded.returncode,'libraries':[s.strip() for s in loaded.stdout.splitlines() if any(x in s for x in ('hccl','acl','runtime','not found'))]}))
probe=prefix/'urma-connect-c8cda59a7ffa'
check=subprocess.run(['/usr/bin/python3',str(probe/'ops/npu_status.py'),str(probe/'env_list.json')],capture_output=True,text=True,timeout=35)
report=json.loads(check.stdout)
print(json.dumps({'record':'current_occupancy','exit_code':check.returncode,'checked_at':report.get('checked_at'),'summary':report.get('summary'),'safe_to_use':report.get('safe_to_use')}))
'''
script='set -eu\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1\n/usr/bin/python3 - <<\'EP16_FAILURE_READ\'\n'+source+'\nEP16_FAILURE_READ\n'
argv=['cmd.exe','/d','/c',str(root/'tssh/tssh.cmd'),'-C','ep16compile','-c','ep16-recompile-93ae1be5cb0f/clusters.json','-I','--timeout','70','--','bash','-s']
r=subprocess.run(argv,input=script.encode(),capture_output=True,timeout=100)
(work/'read.stdout').write_bytes(r.stdout);(work/'read.stderr').write_bytes(r.stderr)
print(json.dumps({'exit_code':r.returncode,'output':r.stdout.decode(errors='replace')[-23000:]},ensure_ascii=True),flush=True)
assert r.returncode==0,'read failed; recover saved output without replaying baseline'
