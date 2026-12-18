"""仅部署和核对 ABEF 配方；禁止启动控制器、设备预检或 NPU 用例。"""
import hashlib
import json
from pathlib import Path
import shlex
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / 'pod2_32')]
import abef1218 as experiment

EXTENSION_SHA = '9c47095fda30729cdc631fa8eec7dfd433c1c6fa32176cebde491973a610f5cc'
LIBRARY_SHA = 'ce5567f8e3d117a7b443095f49a37917ebcc0450d4ceb094c0afed3b6619104b'

NODE = '''import hashlib,json,pathlib,sys
root=pathlib.Path('/home/cyj/combine32-compare')
recipe=pathlib.Path(recipe_path)
report=recipe.parent/'reports'
case=root/case_name
assert not case.exists(),'ABEF_CASE_ALREADY_EXISTS'
assert not list((root/'logs').glob(case_name+'*')),'ABEF_TEST_LOG_ALREADY_EXISTS'
assert not (report/'device-preflight.json').exists()
assert not list(recipe.parent.glob('device-preflight-node*.log')),'ABEF_PREFLIGHT_ALREADY_STARTED'
for process in pathlib.Path('/proc').iterdir():
 if not process.name.isdigit():continue
 try:args=(process/'cmdline').read_bytes().split(b'\\0')
 except (FileNotFoundError,PermissionError,ProcessLookupError):continue
 assert not any(str(recipe/name).encode() in args for name in ('controller1217.py','rank_offset_host1217.py','rank_offset_entry1217.py','abba_pushonly_bench.py')),'ABEF_PROCESS_ALREADY_RUNNING'
for name in ('controller-state.json','start.json','complete.json','progress.json'):
 assert not (report/'perf'/name).exists(),'ABEF_SCHEDULING_ALREADY_STARTED'
manifest=json.loads((root/'pushonly1217-sparse433b607/ep32-build-source.json').read_text())
assert manifest['original_revision']==pin and manifest['host_extension_rebuilt'] and manifest['extension_sha256']==extension_sha
extension=root/'pushonly1217-sparse433b607/deep_gemm/_C.cpython-312-aarch64-linux-gnu.so'
with extension.open('rb') as stream:assert hashlib.file_digest(stream,'sha256').hexdigest()==extension_sha
verified_files=0
if phase=='after':
 for name,text in expected_files.items():
  assert (recipe/name).read_text()==text,'DEPLOYED_ABEF_SOURCE_DIFFERS'
  compile((recipe/name).read_text(),name,'exec')
 sys.path.insert(0,str(recipe))
 import node_impl1217 as impl
 import rank_offset_host1217 as host
 import abba_pushonly_common as common
 impl.verify();assert host.verify_shared_library()==library_sha
 plan=json.loads((recipe/'benchmark-plan.json').read_text())
 assert plan['world_size']==16 and plan['bs']==256 and plan['hidden']==5120 and plan['topk']==6
 assert plan['pattern']=='ABEFFEBA' and plan['target_rows']==formulas and plan['profiling_enabled'] is False
 assert plan['rank_offset_bytes']==1024 and plan['host_lock_path']=='/tmp/megamoe-eight-npu.lock'
 assert plan['memory_only_domain'] is False and plan['comm_initializer']=='TileXRCommInitRankWithSharedQpDomain'
 assert plan['generated']['abba_pushonly_bench.py']==bench_sha
 specs=common.schedule('perf')
 assert len(specs)==320 and common.PATTERN=='ABEFFEBA' and common.FORMULAS==formulas
 assert set(common.PAIRS)=={'E-B','F-E','F-B'}
 verified_files=len(plan['generated'])
print(json.dumps(dict(node=node,phase=phase,recipe=str(recipe),source_revision=pin,
 source_files=len(expected_files) if phase=='after' else 0,verified_generated_files=verified_files,
 extension_sha256=extension_sha,benchmark_sha256=bench_sha if phase=='after' else None,
 controllers_started=0,preflights_started=0,performance_cases_started=0,new_npu_tests=0,
 processes_stopped=0)),flush=True)
'''

PROGRAM = '''import concurrent.futures as cf,json,pathlib,shlex,subprocess as sp
recipe=pathlib.Path(recipe_path)
report=recipe.parent/'reports/perf'
for name in ('controller-state.json','start.json','complete.json','progress.json'):
 assert not (report/name).exists(),'ABEF_SCHEDULING_ALREADY_STARTED'
for process in pathlib.Path('/proc').iterdir():
 if not process.name.isdigit():continue
 try:args=(process/'cmdline').read_bytes().split(b'\\0')
 except (FileNotFoundError,PermissionError,ProcessLookupError):continue
 assert str(recipe/'controller1217.py').encode() not in args,'ABEF_CONTROLLER_ALREADY_RUNNING'
def one(node):
 source='node='+repr(node)+'\\nphase='+repr(phase)+'\\nexpected_files='+repr(expected_files)+'\\n'
 source+='pin='+repr(pin)+'\\nextension_sha='+repr(extension_sha)+'\\nlibrary_sha='+repr(library_sha)+'\\n'
 source+='bench_sha='+repr(bench_sha)+'\\nformulas='+repr(formulas)+'\\n'+node_source
 source='recipe_path='+repr(recipe_path)+'\\ncase_name='+repr(case_name)+'\\n'+source
 result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],
  input=source,capture_output=True,text=True,timeout=75)
 rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
 assert result.returncode==0 and len(rows)==1,'ABEF_DEPLOYMENT_CHECK_FAILED'
 return rows[0]
with cf.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(one,selected_nodes))
print(json.dumps(dict(stage='ABEF_DEPLOYMENT_CHECK',phase=phase,nodes=rows,
 controllers_started=0,preflights_started=0,performance_cases_started=0,new_npu_tests=0)),flush=True)
'''


def inspect(phase, files, build):
    assert phase in ('before', 'after')
    program = 'opts=' + repr(experiment.OPTS) + '\nnode_source=' + repr(NODE) + '\n'
    program += 'phase=' + repr(phase) + '\nexpected_files=' + repr(files) + '\n'
    program += 'recipe_path=' + repr(str(experiment.RECIPE)) + '\nselected_nodes=' + repr(experiment.NODES) + '\n'
    batch = experiment.RECIPE.parent.parent.name
    program += 'case_name=' + repr('sentinel-16p-bs256-' + batch + '-tokenmajor-perf-mte') + '\n'
    program += 'pin=' + repr(experiment.PIN) + '\nextension_sha=' + repr(build['extension_sha256']) + '\n'
    program += 'library_sha=' + repr(LIBRARY_SHA) + '\nformulas=' + repr(experiment.FORMULAS) + '\n'
    program += 'bench_sha=' + repr(hashlib.sha256(files['abba_pushonly_bench.py'].encode()).hexdigest()) + '\n' + PROGRAM
    code, rows = experiment.driver.relay('python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())'),
                                         source=program, timeout=110, label='abef-deploy-' + phase)
    assert code == 0 and len(rows) == 1 and len(rows[0]['nodes']) == 2
    return rows[0]


def main():
    experiment.OUTPUT.mkdir(parents=True, exist_ok=True)
    experiment.driver.OUTPUT = experiment.OUTPUT
    build = json.loads((experiment.BUILD_OUTPUT / 'build-complete.json').read_text(encoding='utf-8'))
    assert build['revision'] == experiment.PIN and build['nodes'] == [58, 59] and build['host_extension_rebuilt']
    assert build['extension_sha256'] == EXTENSION_SHA
    files = experiment.sources()
    inspect('before', files, build)
    experiment.prepare()
    after = inspect('after', files, build)
    receipt = dict(stage='ABEF_DEPLOYMENT_ONLY_COMPLETE',nodes=experiment.NODES,recipe=str(experiment.RECIPE),
        native_revision=experiment.PIN,benchmark_sha256=hashlib.sha256(files['abba_pushonly_bench.py'].encode()).hexdigest(),
        expected_native_kernel_sha256=experiment.KERNEL_SHA,extension_sha256=build['extension_sha256'],
        pattern=experiment.PATTERN,target_rows=experiment.FORMULAS,node_checks=after['nodes'],
        controllers_started=0,preflights_started=0,performance_cases_started=0,new_profiling_cases=0,new_npu_tests=0,
        processes_stopped=0)
    (experiment.OUTPUT/'deployment-only-receipt.json').write_text(json.dumps(receipt,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(receipt,separators=(',',':')),flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
