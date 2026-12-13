"""优先准备32p/E192独立worker、控制模板与四机CPU布局证据；不启动NPU。"""
import argparse
import ast
import concurrent.futures
import hashlib
import json
from pathlib import Path
import shlex
import sys

from prepare_half_experts32 import parameterize_experts
from run_queued64_full import BASE_SHA,WORKER_SHA
from run_stage_capability_smokes import TEMPLATE_SHA,WORKER_SHA as STAGE_SHA


INNER=r'''
import hashlib,json,sys
from pathlib import Path
sys.path.insert(0,'/run/pr3-ep32-build/venv/lib/python3.12/site-packages')
import torch,torch_npu,deep_gemm
assert not torch.npu.is_initialized(),'CPU preflight must not initialize NPU'
loaded_extension=Path(deep_gemm._C.__file__).resolve()
assert loaded_extension.is_relative_to(Path('/run/pr3-ep32-build/venv').resolve()),'wrong Host extension: '+str(loaded_extension)
rows=[]
for dispatch in (False,True):
 for bs in (32,64,128,256,512,1024):
  size,_=deep_gemm._C.get_symm_buffer_size_for_mega_moe(32,192,bs,6,5120,2304,'fp8xfp4','swiglu',1,0,dispatch)
  rows.append(dict(world_size=32,num_experts=192,experts_per_rank=6,capacity=bs,dispatch_urma_write_layout=dispatch,
   workspace_bytes=size,planned_registration_bytes=size+(4<<20),uint32_registration_bound_pass=0<size<size+(4<<20)<=2**32-1))
assert not torch.npu.is_initialized(),'layout computation initialized NPU unexpectedly'
assert all(r['uint32_registration_bound_pass'] for r in rows)
print('E192_CPU_LAYOUT_RESULT='+json.dumps(dict(cpu_layout_status='PASS',npu_workloads_started=False,npu_initialized=False,
 rows=rows,actual_domain_registration='NOT_RUN',device_validation='NOT_RUN',
 host_extension_path=str(loaded_extension),host_extension_sha256=hashlib.sha256(loaded_extension.read_bytes()).hexdigest())),flush=True)
'''

OUTER=r'''
import json,subprocess,types,uuid
from pathlib import Path
helpers=types.ModuleType('runtime');exec(compile(COMMON,'verified-common','exec'),helpers.__dict__)
helpers.HOST=HOST
# 复用原32p已通过运行器的镜像清单及runtime身份验证，不混用64p镜像。
execute,image=helpers.runtime()
assert image==json.loads(helpers.IMAGE_INFO.read_text())['image_id'],'verified32 runtime/manifest mismatch'
result=subprocess.run(execute+['/bin/bash','--noprofile','--norc','-c',SHELL],stdin=subprocess.DEVNULL,capture_output=True,text=True,timeout=80)
capture=Path('/run/deepep-tilexr-pr3/out')/('e192-cpu-layout-'+uuid.uuid4().hex[:12])
capture.mkdir()
(capture/'stdout.log').write_text(result.stdout)
(capture/'stderr.log').write_text(result.stderr)
(capture/'receipt.json').write_text(json.dumps(dict(exit_code=result.returncode,npu_workloads_started=False,
 stdout_bytes=len(result.stdout.encode()),stderr_bytes=len(result.stderr.encode())))+'\n')
try:
 if len(result.stdout.encode())>2*1024*1024:raise ValueError('CPU output capture exceeds selected parse bound')
 report=parse_cpu_layout_output(result.stdout,result.returncode)
except (ValueError,KeyError,TypeError) as error:
 errors=[line[:240] for line in result.stderr.splitlines() if any(x in line for x in ('Error','Assertion','File '))]
 report=dict(cpu_layout_status='FAIL',exit_code=result.returncode,errors=errors[-5:],parser_error=str(error)[:240],npu_workloads_started=False)
report['capture_directory']=str(capture)
report['cpu_probe_exit_code']=result.returncode
report['trailing_nonresult_lines']=sum(bool(line.strip()) for line in result.stdout.splitlines() if not line.startswith('E192_CPU_LAYOUT_RESULT='))
report['container_image']=image
report['container_manifest']=str(helpers.IMAGE_INFO)
print(json.dumps(report),flush=True)
'''


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--args-file',type=Path,required=True,help='显式空JSON；仅65–68已验证容器，生成E192全模式worker并调用纯CPU布局API；不建域、不注册设备内存、不启动NPU；当前E384窗可继续收尾。')
    args=p.parse_args();assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    base=(runs/'pr3-pod2-full-mte-native-A1-20261212/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(base.encode()).hexdigest()==BASE_SHA
    payload=next(ast.literal_eval(n.value) for n in ast.parse(base).body if isinstance(n,ast.Assign)
        and any(isinstance(t,ast.Name) and t.id=='PAYLOAD' for t in n.targets))
    assert hashlib.sha256(payload['worker'].encode()).hexdigest()==WORKER_SHA
    full=parameterize_experts(payload['worker'])
    stage_source=Path(__file__).with_name('pod2_stage_capability_worker.py').read_text(encoding='utf-8')
    assert hashlib.sha256(stage_source.encode()).hexdigest()==STAGE_SHA
    stage=parameterize_experts(stage_source)
    assert hashlib.sha256(full.encode()).hexdigest()=='6dfe1edaba26b46ddb12fbfbe07854fcca5d09a0902c3f00c65375f1f10f48b5'
    assert hashlib.sha256(stage.encode()).hexdigest()=='b848de4e33cffec52497b7c64b0be4a0d50a258dd92a393a85f6ff76536d8067'
    (output/'worker_full_e192.py').write_text(full,encoding='utf-8',newline='\n')
    (output/'worker_stage_e192.py').write_text(stage,encoding='utf-8',newline='\n')
    source=(runs/'pr3-pod2-dispatch-mte-pair-20261213/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(source.encode()).hexdigest()==TEMPLATE_SHA
    marker="mode='dispatch';transport='mte';stages=['dispatch']";assert source.count(marker)==1
    prefix=source[:source.index(marker)]
    prefix=prefix.replace("PAYLOAD['worker']=STAGE_WORKER","STAGE_WORKER=NEW_WORKER\nPAYLOAD['worker']=STAGE_WORKER")
    setup=dict(__name__='e192_cpu_setup',__file__=str(output/'setup.py'),NEW_WORKER=stage)
    exec(compile(prefix,'verified-e192-stage-setup','exec'),setup)
    for name,text in [('host',setup['PAYLOAD']['host']),('controller',setup['controller'])]:
        (output/f'{name}_e384_template.py').write_text(text,encoding='utf-8',newline='\n')
    (output/'stage-payload-template.json').write_text(json.dumps(setup['PAYLOAD']),encoding='utf-8')
    sys.path.insert(0,str(runs/'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64'))
    from direct_ssh import DirectSSH
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    shell='set -e\nsource /opt/pr3/runtime.env.sh\n'+shlex.join(['/run/pr3-ep32-build/venv/bin/python3','-B','-c',INNER])
    with DirectSSH(output/'e192-cpu-layout-logs',HELPER) as ssh:
        def query(host):
            prelude='HOST='+repr(host)+'\nCOMMON='+repr(payload['common'])+'\nSHELL='+repr(shell)+'\n'
            parser_source=Path(__file__).with_name('e192_cpu_result.py').read_text(encoding='utf-8')
            return ssh.run(host,remote_script(parser_source+'\n'+OUTER,prelude),'e192-layout-'+host.rsplit('.',1)[1],timeout=110)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            nodes=list(pool.map(query,['7.248.102.'+str(i) for i in range(65,69)]))
    layout_ok=all(n.get('cpu_layout_status')=='PASS' and n.get('npu_initialized') is False for n in nodes)
    report=dict(status='PASS' if layout_ok else 'FAIL',purpose='E192 worker and CPU layout preparation only; no device PASS',
        num_experts=192,experts_per_rank=6,priority='E192 before furtherE384 windows',npu_workloads_started=False,
        workers=dict(full_sha256=hashlib.sha256(full.encode()).hexdigest(),stage_sha256=hashlib.sha256(stage.encode()).hexdigest()),
        sdk={k:v for k,v in setup['sdk'].items() if k in ('sdk_commit','sdk_library_sha256','sdk_source','sdk_install','test_source_commit','host_publish_dir')},
        nodes=nodes,actual_domain_registration='NOT_RUN',device_validation='NOT_RUN',
        reference_policy='All192: newlayout/newreference/newhash; never reuse384 performance or correctnesshash')
    (output/'e192-preflight-proof.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    failures=[{k:n[k] for k in ('host','status','reason','cpu_layout_status','errors','parser_error','capture_directory') if k in n}
        for n in nodes if n.get('cpu_layout_status')!='PASS']
    assert layout_ok,'E192 CPU layout unavailable; no device launch: '+json.dumps(failures)[:3000]
    assert len({n['host_extension_sha256'] for n in nodes})==1,'Host extensions differ'
    assert all(n['rows']==nodes[0]['rows'] for n in nodes),'E192 layouts differ acrosshosts'
    # 精确控制模板的适配契约，最多8行本任务自有源码片段；不导出完整脚本。
    report['host_contract_lines']=[x.strip()[:450] for x in setup['PAYLOAD']['host'].splitlines() if any(k in x for k in ('args=','args =','num_experts','384','WORKER_CODE'))][:4]
    report['controller_contract_lines']=[x.strip()[:450] for x in setup['controller'].splitlines() if any(k in x for k in ('run_id=','WORKER_SHA','worker_sha256','reference','384'))][:4]
    report['full_template_structure']=dict(payload_keys=sorted(payload),
        string_assignments=[dict(name=t.id,bytes=len(n.value.value)) for n in ast.parse(base).body
            if isinstance(n,ast.Assign) and isinstance(n.value,ast.Constant) and isinstance(n.value.value,str)
            for t in n.targets if isinstance(t,ast.Name)],
        functions=[n.name for n in ast.parse(base).body if isinstance(n,ast.FunctionDef)])
    for n in report['nodes'][1:]:n['rows']='identical to firsthost'
    print(json.dumps(report),flush=True)


if __name__=='__main__':main()
