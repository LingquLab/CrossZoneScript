"""只读检查59打包及62/63复制/部署的保存状态，不启动预检或测试。"""
import json
from pathlib import Path
import shlex
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / 'pod2_32')]
import tilexr1216_ep16 as driver
from preload_build import OPTS

OUTPUT = Path('D:/1-code/261209_mega/profiling/1218_pod3_abef6263_ep16')

NODE = '''import hashlib,json,pathlib
root=pathlib.Path('/home/cyj/combine32-compare');batch=root/'pod3abef6263-1218';stage=batch/'transfer'
def read(path):
 if not path.is_file():return {}
 try:return json.loads(path.read_text())
 except json.JSONDecodeError:return dict(incomplete_write=True)
def info(path):
 return dict(name=path.name,exists=path.exists(),bytes=path.stat().st_size if path.is_file() else None)
active=[]
for process in pathlib.Path('/proc').iterdir():
 if not process.name.isdigit():continue
 try:args=(process/'cmdline').read_bytes().split(b'\\0')
 except (FileNotFoundError,PermissionError,ProcessLookupError):continue
 if any(str(batch/name).encode() in args for name in ('transfer/abef_copy6263_node1218.py','transfer/abef_copy6263_node1218_v2.py','ep16/recipe/controller1217.py','ep16/recipe/rank_offset_host1217.py','ep16/recipe/rank_offset_entry1217.py')):active.append(int(process.name))
source=root/'pushonly1217-sparse433b607';manifest=read(source/'ep32-build-source.json')
extension=source/'deep_gemm/_C.cpython-312-aarch64-linux-gnu.so'
digest=None
if extension.is_file():
 with extension.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
print(json.dumps(dict(node=node,active_task_pids=active,source_exists=source.exists(),
 manifest={key:manifest[key] for key in ('original_revision','extension_sha256','host_extension_rebuilt') if key in manifest},
 actual_extension_sha256=digest,transfer_files=[info(stage/name) for name in ('abef_copy6263_node1218.py','abef_copy6263_node1218_v2.py','sparse-source.tar.gz','sparse-source-v2.tar.gz','received-source.tar.gz','received-source-v2.tar.gz')],
 bundle_receipt=read(stage/'bundle-receipt-v2.json'),install_receipt=read(stage/'snapshot-install-complete-v2.json'),
 recipe_exists=(batch/'ep16/recipe').is_dir(),case_exists=(root/'sentinel-16p-bs256-pod3abef6263-1218-tokenmajor-perf-mte').exists(),
 preflight_logs=len(list((batch/'ep16').glob('device-preflight-node*.log'))),new_npu_tests=0)),flush=True)
'''

PROGRAM = '''import concurrent.futures as cf,json,pathlib,shlex,subprocess as sp
stage=pathlib.Path('/home/cyj/combine32-compare/pod3abef6263-1218/transfer')
def one(node):
 source='node='+str(node)+'\\n'+node_source
 result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')],input=source,capture_output=True,text=True,timeout=45)
 rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
 assert result.returncode==0 and len(rows)==1,'SAVED_ABEF_DEPLOY_STATE_UNAVAILABLE'
 return rows[0]
with cf.ThreadPoolExecutor(max_workers=3) as pool:nodes=list(pool.map(one,[59,62,63]))
logs=[]
for name in ('source-pack.log','install-node62.log','install-node63.log','source-pack-v2.log','install-v2-node62.log','install-v2-node63.log'):
 path=stage/name
 if not path.is_file():continue
 errors=[line.strip()[:300] for line in path.read_text(errors='replace').splitlines() if line.strip().startswith(('AssertionError:','FileNotFoundError:','PermissionError:','RuntimeError:','SyntaxError:','OSError:'))]
 logs.append(dict(name=name,terminal_errors=errors[-4:]))
print(json.dumps(dict(stage='ABEF_6263_SAVED_DEPLOY_STATUS',nodes=nodes,logs=logs,
 relay_archive_exists=(stage/'sparse-source.tar.gz').is_file(),relay_partial_exists=(stage/'sparse-source.tar.gz.part').exists(),
 copy_complete_exists=(stage/'copy-complete-v2.json').is_file(),new_npu_tests=0,processes_stopped=0)),flush=True)
'''


def main():
    driver.OUTPUT = OUTPUT
    source = 'opts=' + repr(OPTS) + '\nnode_source=' + repr(NODE) + '\n' + PROGRAM
    code, rows = driver.relay('python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())'),
                               source=source, timeout=90, label='abef6263-saved-deploy-status')
    assert code == 0 and len(rows) == 1
    logs = []
    for path in sorted(OUTPUT.glob('abef6263-snapshot-copy-*.log')):
        errors = [line.strip()[:300] for line in path.read_text(encoding='utf-8', errors='replace').splitlines()
                  if line.strip().startswith(('AssertionError:', 'FileNotFoundError:', 'PermissionError:', 'RuntimeError:', 'SyntaxError:', 'OSError:'))]
        logs.append(dict(name=path.name, terminal_errors=errors[-4:]))
    print(json.dumps(dict(stage='ABEF_6263_SAVED_WINDOWS_LOGS',logs=logs,new_npu_tests=0)),flush=True)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
