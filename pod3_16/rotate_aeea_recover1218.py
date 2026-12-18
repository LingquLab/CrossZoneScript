"""只验证并导出已经完成的 AEEA 节点结果，禁止启动或重跑 NPU 测试。"""
import hashlib
import json
from pathlib import Path
import shlex
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / 'pod2_32')]
import rotate_aeea1218 as perf

NODE = '''import hashlib,json,pathlib,sys
recipe=pathlib.Path('/home/cyj/combine32-compare/pod3rotate1218/ep16/recipe')
for name,text in expected_files.items():
 assert (recipe/name).read_text()==text,'SAVED_AEEA_RECIPE_CHANGED'
for process in pathlib.Path('/proc').iterdir():
 if not process.name.isdigit():continue
 try:args=(process/'cmdline').read_bytes().split(b'\\0')
 except (FileNotFoundError,PermissionError,ProcessLookupError):continue
 assert not any(str(recipe/name).encode() in args for name in ('rank_offset_host1217.py','rank_offset_entry1217.py','abba_pushonly_bench.py')),'AEEA_NODE_STILL_RUNNING'
sys.path.insert(0,str(recipe))
import node_impl1217 as impl
import rank_offset_host1217 as host
result=dict(impl.run(config,existing=True),**host.validate_offset(config))
folder=pathlib.Path('/home/cyj/combine32-compare')/config['case']/('node'+str(config['rank']))
counts=[];holes=0;extensions=set();record_hashes={}
for rank in range(config['rank']*8,config['rank']*8+8):
 path=folder/f'rank{rank:02d}.json'
 data=path.read_bytes();records=json.loads(data);assert len(records)==160
 counts.append(len(records));record_hashes[str(rank)]=hashlib.sha256(data).hexdigest()
 identity=json.loads(path.with_name(f'rank{rank:02d}-abba-identity.json').read_text())
 extensions.add(identity['extension_sha256'])
 assert identity['binary_before']['sha256']==identity['binary_after']['sha256']==kernel_sha
 assert identity['combine_route_stride']==2 and identity['combine_bank_rows']==3328
 for row in records:
  if row['holes_checked']:
   assert row['mode']=='E' and row['holes_untouched']
   holes+=1
assert extensions=={extension_sha} and holes==16
assert result['status']=='PASS' and result['exit_code']==0 and result['ranks']==8
assert result['phase_traces']==0 and result['workspace_bytes']==593496064 and result['kernel_sha256']==kernel_sha
print(json.dumps(dict(result,node=node,records_per_rank=counts,hole_rank_checks=holes,
 extension_sha256=extension_sha,record_sha256=record_hashes,new_npu_tests=0,tests_reexecuted=False)),flush=True)
'''

PROGRAM = '''import concurrent.futures as cf,datetime,fcntl,json,pathlib,shlex,subprocess as sp
recipe=pathlib.Path('/home/cyj/combine32-compare/pod3rotate1218/ep16/recipe')
report=recipe.parent/'reports/perf'
lock=(report/'controller.lock').open('a');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
for process in pathlib.Path('/proc').iterdir():
 if not process.name.isdigit():continue
 try:args=(process/'cmdline').read_bytes().split(b'\\0')
 except (FileNotFoundError,PermissionError,ProcessLookupError):continue
 assert str(recipe/'controller1217.py').encode() not in args,'AEEA_CONTROLLER_STILL_RUNNING'
state=json.loads((report/'controller-state.json').read_text())
assert state['status']=='EXITED' and state['exit_code']==1,'ONLY_RECOVER_INSPECTED_INTERRUPTED_CONTROLLER'
nodes=json.loads((report/'nodes.json').read_text());assert nodes==[58,59]
start=json.loads((report/'start.json').read_text())
assert start['world_size']==16 and start['revisions']=={'tokenmajor':pin} and len(start['cases'])==1
configuration=start['cases'][0]
case='sentinel-16p-bs256-pod3rotate1218-tokenmajor-perf-mte'
assert configuration==dict(case=case,variant='tokenmajor',phase='perf',repeat=1,bs=256,backend='mte',port=63851,domain=2851)
original=json.loads((report/(case+'-results.json')).read_text())
assert len(original)==2 and sorted(row['node'] for row in original)==nodes
for row in original:
 assert row['status']=='PASS' and row['exit_code']==row['process_exit']==0 and row['ranks']==8
 assert row['revision']==pin and row['phase_traces']==0 and row['payload_checked'] and not row['output_checked']
 assert row['host_lock_path']=='/tmp/megamoe-eight-npu.lock' and row['host_lock_held']
 assert row['processes_stopped']==row['temporary_mounts']==0 and row['tilexr_library_sha256']==library_sha
 assert row['kernel_sha256']==kernel_sha and row['workspace_bytes']==593496064 and row['rank_offset_bytes']==1024
def one(node):
 config=dict(configuration,nodes=nodes,rank=nodes.index(node),master='7.248.102.58')
 source='node='+repr(node)+'\\nconfig='+repr(config)+'\\nexpected_files='+repr(expected_files)+'\\n'
 source+='kernel_sha='+repr(kernel_sha)+'\\nextension_sha='+repr(extension_sha)+'\\n'+node_source
 result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],
  input=source,capture_output=True,text=True,timeout=90)
 (report/('saved-recovery-node'+str(node)+'.log')).write_text(result.stdout+'\\n'+result.stderr)
 rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
 assert result.returncode==0 and len(rows)==1,'SAVED_AEEA_NODE_VALIDATION_FAILED'
 return rows[0]
with cf.ThreadPoolExecutor(max_workers=2) as pool:verified=list(pool.map(one,nodes))
assert sum(row['ranks'] for row in verified)==16 and sum(row['hole_rank_checks'] for row in verified)==32
summary=dict(configuration,nodes=nodes,ranks=16,traces=0,revision=pin,output_checked=False)
recovery=dict(stage='ROTATE_AEEA_SAVED_CASE_VERIFIED',nodes=nodes,completed=[summary],
 original_controller_state=state,node_verification=verified,host_lock_held_during_original_test=True,
 new_npu_tests=0,tests_reexecuted=False,processes_stopped=0)
def preserve_write(path,value):
 if path.exists():assert json.loads(path.read_text())==value,'CONFLICTING_SAVED_AEEA_RECOVERY'
 else:
  temporary=path.with_name(path.name+'.recovery-part')
  with temporary.open('x') as stream:json.dump(value,stream,indent=2)
  temporary.rename(path)
preserve_write(report/'saved-case-recovery.json',recovery)
preserve_write(report/'complete.json',[summary])
preserve_write(report/'progress.json',[summary])
print(json.dumps(recovery,separators=(',',':')),flush=True)
'''


def main():
    perf.driver.OUTPUT = perf.OUTPUT
    saved = perf.status()
    assert not saved['controller_running'], 'AEEA_CONTROLLER_STILL_RUNNING'
    build = json.loads((perf.BUILD_OUTPUT / 'build-complete.json').read_text(encoding='utf-8'))
    assert build['revision'] == perf.PIN and build['nodes'] == [58, 59] and build['host_extension_rebuilt']
    assert build['extension_sha256'] == '9c47095fda30729cdc631fa8eec7dfd433c1c6fa32176cebde491973a610f5cc'
    program = 'opts=' + repr(perf.OPTS) + '\nnode_source=' + repr(NODE) + '\n'
    program += 'pin=' + repr(perf.PIN) + '\nkernel_sha=' + repr(perf.KERNEL_SHA) + '\n'
    program += 'extension_sha=' + repr(build['extension_sha256']) + '\nexpected_files=' + repr(perf.sources()) + '\n'
    program += "library_sha='ce5567f8e3d117a7b443095f49a37917ebcc0450d4ceb094c0afed3b6619104b'\n" + PROGRAM
    code, rows = perf.driver.relay('python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())'),
                                   source=program, timeout=160, label='rotate-saved-case-recovery')
    assert code == 0 and len(rows) == 1 and rows[0]['stage'] == 'ROTATE_AEEA_SAVED_CASE_VERIFIED'
    verified = rows[0]
    saved = perf.status()
    assert not saved['controller_running'] and len(saved['completed']) == 1
    perf.export(saved, build)
    path = perf.OUTPUT / 'perf-summary.json'
    result = json.loads(path.read_text(encoding='utf-8'))
    assert result['stage'] == 'ROTATE_AEEA_PERFORMANCE_COMPLETE' and result['pattern'] == 'AEEA'
    result.update(stage='ROTATE_AEEA_SAVED_PERFORMANCE_RECOVERED',new_npu_tests=0,tests_reexecuted=False,
                  host_lock_held_on_both_nodes=True,processes_stopped=0,temporary_mounts_after_test=0,
                  original_test_task_id='pod3-rotate-aeea-perf1218',original_test_iteration=2,
                  original_bridge_status='CANCELLED',original_controller_state=verified['original_controller_state'],
                  extension_sha256=build['extension_sha256'])
    path.write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    (perf.OUTPUT/'summary.json').write_text(json.dumps({'perf':result},indent=2)+'\n',encoding='utf-8')
    print(json.dumps({key:value for key,value in result.items() if key not in ('round_max_us','blocks','per_rank')},
                     separators=(',',':')),flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
