"""只读检查稀疏候选构建与路径错误残留；不启动构建或NPU测试。"""
import json
from pathlib import Path
import shlex
import sys

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parent/'pod2_32')]
import tilexr1216_ep16 as driver
from preload_build import OPTS

OUTPUT=Path('D:/1-code/261209_mega/profiling/1217_pod3_sparse_abba_ep16')

NODE='''import json,pathlib
root=pathlib.Path('/home/cyj/combine32-compare')
recipe=root/'pod3sparse1217/ep16/recipe';source=root/'pushonly1217-sparse433b607'
def read(path):
 if not path.is_file():return {}
 try:return json.loads(path.read_text())
 except json.JSONDecodeError:return dict(incomplete_write=True)
manifest=read(source/'ep32-build-source.json');state=read(recipe/'host-build-state.json')
active=[]
for entry in pathlib.Path('/proc').iterdir():
 if not entry.name.isdigit():continue
 try:args=(entry/'cmdline').read_bytes().split(b'\\0')
 except (FileNotFoundError,PermissionError,ProcessLookupError):continue
 if any(value.endswith(b'/sparse_node_build1217.py') and b'pod3sparse1217' in value for value in args):active.append(int(entry.name))
malformed=pathlib.Path(chr(92).join(('', 'home','cyj','combine32-compare','pod3sparse1217','ep16','recipe')))
print(json.dumps(dict(node=node,source_exists=source.exists(),normal_recipe_exists=recipe.exists(),
 manifest={key:manifest[key] for key in ('original_revision','host_extension_rebuilt','extension_sha256','combine_route_stride') if key in manifest},
 host_build_state=state,active_host_build_pids=active,malformed_recipe_exists=malformed.exists(),
 candidate_receipt=read(recipe/'candidate-source.json'),
 performance_case_exists=(root/'sentinel-16p-bs256-pod3sparse1217-tokenmajor-perf-mte').exists())),flush=True)
'''

PROGRAM='''import concurrent.futures as cf,json,pathlib,shlex,subprocess as sp
recipe=pathlib.Path('/home/cyj/combine32-compare/pod3sparse1217/ep16/recipe')
def one(node):
 source='node='+str(node)+'\\n'+node_source
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],
  input=source,capture_output=True,text=True,timeout=35)
 rows=[json.loads(line) for line in r.stdout.splitlines() if line.startswith('{')]
 assert r.returncode==0 and len(rows)==1,'SPARSE_SAVED_NODE_STATE_UNAVAILABLE'
 return rows[0]
with cf.ThreadPoolExecutor(max_workers=2) as pool:nodes=list(pool.map(one,[58,59]))
print(json.dumps(dict(stage='SPARSE_BUILD_SAVED_STATUS',nodes=nodes,normal_recipe_exists=recipe.exists(),
 host_build_complete_exists=(recipe/'host-build-complete.json').is_file(),new_npu_tests=0,tests_reexecuted=False,processes_stopped=0)),flush=True)
'''


def main():
    OUTPUT.mkdir(parents=True,exist_ok=True);driver.OUTPUT=OUTPUT
    program='opts='+repr(OPTS)+'\nnode_source='+repr(NODE)+'\n'+PROGRAM
    code,rows=driver.relay('python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())'),source=program,timeout=80,label='saved-build-status')
    assert code==0 and len(rows)==1
    logs=[]
    for path in sorted(OUTPUT.glob('source-host-build-*.log')):
        text=path.read_text(encoding='utf-8',errors='replace')
        logs.append(dict(name=path.name,markers=[word for word in ('FileNotFoundError','SPARSE_NODE_PREPARATION_FAILED',
            'SPARSE_HOST_BUILD_FAILED','SPARSE_HOST_BUILD_COMPLETE','SyntaxError') if word in text]))
    print(json.dumps(dict(stage='SPARSE_WINDOWS_BUILD_SAVED_STATUS',build_complete_exists=(OUTPUT/'build-complete.json').is_file(),
        candidate_receipt_exists=(OUTPUT/'prepare/candidate-source.json').is_file(),logs=logs,new_npu_tests=0)),flush=True)
    return 0


if __name__=='__main__':raise SystemExit(main())
