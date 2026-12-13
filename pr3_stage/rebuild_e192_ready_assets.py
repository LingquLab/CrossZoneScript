"""读取四机实时就绪文件和二进制哈希，新建独立清单并CPU检验full前置条件。"""
import argparse
import ast
import concurrent.futures
import contextlib
import hashlib
import io
import json
from pathlib import Path
import sys

import prepare_e192_full_assets as assets
from run_queued64_full import BASE_SHA


REMOTE=r'''
import ast,hashlib,json,subprocess,types
from pathlib import Path
from types import SimpleNamespace
config=dict(CONFIG);config.update(host=HOST,node=NODE,candidate=EXPECTED_CANDIDATE,wheel_sha256=EXPECTED_WHEEL)
tree=ast.parse(HOST_SOURCE)
definitions={t.id:n.value for n in ast.walk(tree) if isinstance(n,ast.Assign) for t in n.targets if isinstance(t,ast.Name)}
ready_assignments=sorted([n for n in ast.walk(tree) if isinstance(n,ast.Assign)
 and any(isinstance(t,ast.Name) and t.id=='ready' for t in n.targets)
 and isinstance(n.value,ast.Call) and isinstance(n.value.func,ast.Attribute) and n.value.func.attr=='loads'],key=lambda n:n.lineno)
assert ready_assignments,'live ready metadata assignment unavailable'
ready=ready_assignments[0].value
read=ready.args[0];assert isinstance(read,ast.Call) and isinstance(read.func,ast.Attribute) and read.func.attr=='read_text'
path_expression=read.func.value
env=dict(Path=Path,CONFIG=config,host=HOST,node=NODE,hosts=config['hosts'],
 helpers=SimpleNamespace(CID='deepep-tilexr-pr3',LOCAL=Path('/run/deepep-tilexr-pr3'),HOST=HOST),
 local=Path('/run/deepep-tilexr-pr3/out')/config['run_id'],control=Path(config['control']))
def evaluate(n,seen=()):
 if isinstance(n,ast.Constant):return n.value
 if isinstance(n,ast.Name):
  if n.id in env:return env[n.id]
  assert n.id not in seen and n.id in definitions,'unresolved pure ready path: '+n.id
  return evaluate(definitions[n.id],seen+(n.id,))
 if isinstance(n,ast.BinOp):
  a=evaluate(n.left,seen);b=evaluate(n.right,seen)
  if isinstance(n.op,ast.Div):return a/b
  if isinstance(n.op,ast.Add):return a+b
 if isinstance(n,ast.Subscript):return evaluate(n.value,seen)[evaluate(n.slice,seen)]
 if isinstance(n,ast.Attribute) and n.attr in ('CID','LOCAL','HOST','parent'):return getattr(evaluate(n.value,seen),n.attr)
 if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and n.func.id=='Path':return Path(*[evaluate(x,seen) for x in n.args])
 if isinstance(n,ast.JoinedStr):return ''.join(str(evaluate(x.value,seen)) if isinstance(x,ast.FormattedValue) else x.value for x in n.values)
 raise ValueError('unsupported pure ready path expression: '+ast.dump(n)[:240])
path=Path(evaluate(path_expression));assert path.is_absolute() and path.is_file() and path.stat().st_size<2*1024*1024
data=json.loads(path.read_text())
assert data['candidate']==EXPECTED_CANDIDATE and data['wheel_sha256']==EXPECTED_WHEEL,'live ready identity differs from verified718/72d'
helpers=types.ModuleType('runtime');exec(compile(COMMON,'verified-runtime','exec'),helpers.__dict__);helpers.HOST=HOST
execute,image=helpers.runtime()
probe="import hashlib,json\nfrom pathlib import Path\npaths="+repr(BINARY_PATHS)+"\nprint(json.dumps({k:hashlib.sha256(Path(p).read_bytes()).hexdigest() for k,p in paths.items()}))\n"
result=subprocess.run(execute+['/run/pr3-ep32-build/venv/bin/python3','-B','-c',probe],capture_output=True,text=True,timeout=35)
assert result.returncode==0,'CPU binary hash read failed'
hashes=json.loads(result.stdout.splitlines()[-1])
assert hashes['host_extension']==EXPECTED_EXTENSION and hashes['sdk_library']==EXPECTED_SDK_LIBRARY,'live binary identity changed'
print(json.dumps(dict(status='ready',host=HOST,candidate=data['candidate'],wheel_sha256=data['wheel_sha256'],
 source_ready_file=str(path),source_ready_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
 host_extension_sha256=hashes['host_extension'],sdk_library_sha256=hashes['sdk_library'],container_image=image,npu_workloads_started=False)),flush=True)
'''


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--args-file',type=Path,required=True,help='显式空JSON；固定65–68，只读full Host使用的实际ready文件及已验证容器内Host/SDK二进制，生成本任务新清单；保留旧清单。随后仅CPU走到DirectSSH边界，不启动NPU。')
    args=p.parse_args();assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    original=(runs/'pr3-pod2-full-mte-native-A1-20261212/1/execution/script.py').read_text(encoding='utf-8');assert hashlib.sha256(original.encode()).hexdigest()==BASE_SHA
    payload=next(ast.literal_eval(n.value) for n in ast.parse(original).body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='PAYLOAD' for t in n.targets))
    previous=runs/'pr3-pod2-e192-full-failure-evidence-20261213/3/execution/corrected-assets'
    current_payload=json.loads((previous/'payload_full_e192.json').read_text(encoding='utf-8'))
    active=json.loads((runs/'pr3-pod2-e192-full-window-20261213/1/execution/window/active-window.json').read_text(encoding='utf-8'))
    failed_state=json.loads((runs/'pr3-pod2-e192-full-window-20261213/2/execution/e192-full-state.json').read_text(encoding='utf-8'))
    assert failed_state['active_window_exists'] is False
    sys.path.insert(0,str(runs/'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64'))
    from direct_ssh import DirectSSH
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    hosts=['7.248.102.'+str(i) for i in range(65,69)]
    fields=dict(CONFIG=active,HOST_SOURCE=current_payload['host'],COMMON=payload['common'],
        EXPECTED_CANDIDATE=assets.CANDIDATE,EXPECTED_WHEEL=assets.CURRENT_WHEEL,
        EXPECTED_EXTENSION='219437f600bfbc449ceb9a522c4899dcc2aca4cc95a193ff95546bad4f11370d',
        EXPECTED_SDK_LIBRARY='3d4de632cf389ac05bcc8824788683efcf99d54ac1a6f08b9a6b0911039701a0',
        BINARY_PATHS=dict(host_extension='/run/pr3-ep32-build/venv/lib/python3.12/site-packages/deep_gemm/_C.cpython-312-aarch64-linux-gnu.so',sdk_library='/run/pr3-ep32-build/dispatch-sized-11e3d086e1ba/sdk-install/lib64/libtile-comm.so'))
    with DirectSSH(output/'ready-read-logs',HELPER) as ssh:
        def query(item):
            node,host=item;values=dict(fields,HOST=host,NODE=node)
            prefix=''.join(k+'='+repr(v)+'\n' for k,v in values.items())
            return ssh.run(host,remote_script(REMOTE,prefix),'ready-'+str(node),timeout=65)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:ready=list(pool.map(query,enumerate(hosts)))
    assert all(n.get('status')=='ready' for n in ready),'current ready query unavailable: '+json.dumps(ready)[:2500]
    ready_path=output/'current-ready.json';ready_path.write_text(json.dumps(ready,indent=2)+'\n',encoding='utf-8')
    prepared=output/'corrected-assets';prepared.mkdir()
    params=prepared/'args.json';params.write_text(json.dumps(dict(ready_snapshot=ready_path.resolve().relative_to(Path.cwd().resolve()).as_posix()))+'\n',encoding='utf-8')
    old_argv=sys.argv
    try:
        sys.argv=[assets.__file__,'--args-file',str(params)];assets.main()
    finally:sys.argv=old_argv
    code=(prepared/'controller_full_e192.py').read_text(encoding='utf-8')
    new_payload=json.loads((prepared/'payload_full_e192.json').read_text(encoding='utf-8'))
    request=next(ast.literal_eval(n.value) for n in ast.parse(original).body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='REQUESTED' for t in n.targets))
    request.update(backend='native',trial='A1',transport='mte',num_experts=192,window_seconds=1800,
        sdk_library_sha256=fields['EXPECTED_SDK_LIBRARY'],host_publish_dir=active['host_publish_dir'])
    namespace=dict(__name__='ready_semantic_cpu_check',__file__=str(output/'cpu-gate/script.py'),REQUESTED=request,PAYLOAD=new_payload)
    (output/'cpu-gate').mkdir()
    exec(compile(code,'full-controller-semantic-check','exec'),namespace)
    assert namespace['CANDIDATE']==assets.CANDIDATE and namespace['WHEEL']==assets.CURRENT_WHEEL and namespace['HOSTS']==hosts
    class ReachedHostBoundary(Exception):pass
    class DeniedSSH:
        def __init__(self,*a,**k):raise ReachedHostBoundary()
    namespace['DirectSSH']=DeniedSSH
    try:
        with contextlib.redirect_stdout(io.StringIO()):namespace['main']()
    except ReachedHostBoundary:pass
    else:raise AssertionError('full main did not reach explicit host boundary')
    proof=json.loads((prepared/'e192-full-assets-proof.json').read_text(encoding='utf-8'))
    proof['semantic_ready_gate_passed_before_any_host_call']=True
    (prepared/'e192-full-assets-proof.json').write_text(json.dumps(proof,indent=2)+'\n',encoding='utf-8')
    report=dict(status='PASS',purpose='fresh fourhost readiness + CPU full precondition verification only; no workload PASS',
        npu_workloads_started=False,ready=ready,corrected_assets=str(prepared),candidate=proof['candidate'],wheel_sha256=proof['wheel_sha256'],
        host_sha256=proof['host_sha256'],controller_sha256=proof['controller_sha256'],ready_snapshot_sha256=proof['ready_snapshot_sha256'],
        semantic_ready_gate_passed_before_any_host_call=True,failed_second_attempt_no_active_window=True)
    (output/'current-ready-proof.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report),flush=True)


if __name__=='__main__':main()
