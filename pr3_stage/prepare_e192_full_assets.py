"""仅CPU准备E192 full/ABBA资产；复用原生已有full入口，不查询主机或启动NPU。"""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import re

from bootstrap_ports import adapt_controller as safe_bootstrap_controller
from run_e192_stage_pair import change
from run_queued64_full import BASE_SHA,WORKER_SHA
from run_urma_stage_performance import add_prelaunch_diagnostics

FULL_SHA='6dfe1edaba26b46ddb12fbfbe07854fcca5d09a0902c3f00c65375f1f10f48b5'


def extract_controller(tree):
    calls=[n.value for n in tree.body if isinstance(n,ast.Expr) and isinstance(n.value,ast.Call)
        and isinstance(n.value.func,ast.Name) and n.value.func.id=='exec']
    assert len(calls)==1,'expected one pinned full controller exec'
    call=calls[0].args[0]
    assert isinstance(call,ast.Call) and isinstance(call.func,ast.Name) and call.func.id=='compile'
    assert isinstance(call.args[0],ast.Constant) and isinstance(call.args[0].value,str),'full controller is not embedded literal'
    return call.args[0].value


def adapt_full_host(host,sdk):
    for old,new in [
        ("'--tilexr-source','/opt/pr3/TileXR/source'","'--tilexr-source',"+repr(sdk['sdk_source'])),
        ("'--tilexr-install','/opt/pr3/TileXR/install'","'--tilexr-install',"+repr(sdk['sdk_install'])),
        ("'cd /opt/pr3; '",repr('export LD_LIBRARY_PATH='+sdk['sdk_install']+'/lib64:"$LD_LIBRARY_PATH"; cd /opt/pr3; '))]:
        host=change(host,old,new)
    host,count=re.subn(r'seconds=min\((?:600|900|1500),',"seconds=min(CONFIG['window_seconds'],",host)
    assert count==1,'full host timeout boundary missing or ambiguous'
    marker="    (local/'worker.py').write_text(WORKER_CODE)"
    host=change(host,marker,"    library=Path(CONFIG['host_publish_dir'])/'sdk-install/lib64/libtile-comm.so'\n    assert hashlib.sha256(library.read_bytes()).hexdigest()==CONFIG['sdk_library_sha256']\n"+marker)
    marker="        if CONFIG.get('dispatch_urma_write'):args.append('--dispatch-urma-write')"
    host=change(host,marker,"        args+=['--num-experts','192']\n"+marker)
    marker="                        measurement=record['measurement']"
    checks="""                        assert record['num_experts']==192 and record['experts_per_rank']==6
                        assert record['model_variant']=='e192' and record['case']['num_experts']==192
                        assert record['requires_same_experts_reference'] is True
"""
    host=change(host,marker,checks+marker)
    host=host.replace("record['case']==case","record['case']==dict(case,num_experts=192)")
    host=host.replace("record['case'] == case","record['case'] == dict(case,num_experts=192)")
    return add_prelaunch_diagnostics(host)


class ConfigureFull(ast.NodeTransformer):
    def __init__(self):self.deadlines=0;self.config_updates=0
    def visit_Assign(self,node):
        self.generic_visit(node)
        if any(isinstance(t,ast.Name) and t.id=='DEADLINE' for t in node.targets) and isinstance(node.value,ast.Constant) and type(node.value.value) is int:
            node.value=ast.parse("REQUESTED['deadline_epoch']",mode='eval').body;self.deadlines+=1
        return node
    def visit_Call(self,node):
        self.generic_visit(node)
        if isinstance(node.func,ast.Attribute) and isinstance(node.func.value,ast.Name) and node.func.value.id=='config' and node.func.attr=='update':
            present={k.arg for k in node.keywords}
            for key in ('window_seconds','sdk_library_sha256','host_publish_dir'):
                if key not in present:node.keywords.append(ast.keyword(arg=key,value=ast.parse(f"requested[{key!r}]",mode='eval').body))
            if 'num_experts' not in present:node.keywords.append(ast.keyword(arg='num_experts',value=ast.Constant(value=192)))
            self.config_updates+=1
        return node


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--args-file',type=Path,required=True,help='显式空JSON；仅读绿区既有pinned full模板、E192 CPU证明和worker，生成独立full/ABBA运行器资产并做语法/身份检查；无主机命令、无NPU、无修改安装包。')
    args=p.parse_args();assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    base=(runs/'pr3-pod2-full-mte-native-A1-20261212/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(base.encode()).hexdigest()==BASE_SHA
    tree=ast.parse(base)
    payload=next(ast.literal_eval(n.value) for n in tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='PAYLOAD' for t in n.targets))
    assert hashlib.sha256(payload['worker'].encode()).hexdigest()==WORKER_SHA
    prepared=runs/'pr3-pod2-e192-preflight-20261213/6/execution'
    proof=json.loads((prepared/'e192-preflight-proof.json').read_text(encoding='utf-8'))
    assert proof['status']=='PASS' and not proof['npu_workloads_started']
    worker=(prepared/'worker_full_e192.py').read_text(encoding='utf-8')
    assert hashlib.sha256(worker.encode()).hexdigest()==FULL_SHA
    payload['worker']=worker;payload['host']=adapt_full_host(payload['host'],proof['sdk'])
    original=extract_controller(tree)
    (output/'full-controller-original.py').write_text(original,encoding='utf-8',newline='\n')
    controller=safe_bootstrap_controller(original,12)
    if "run_id='ep32-perf-full-'" in controller:
        controller=change(controller,"run_id='ep32-perf-full-'","run_id='ep32-e192-perf-full-'")
    else:
        assert controller.count('ep32-perf-full-')==1,'full run prefix missing or ambiguous'
        controller=controller.replace('ep32-perf-full-','ep32-e192-perf-full-')
    transform=ConfigureFull();ctree=transform.visit(ast.parse(controller));ast.fix_missing_locations(ctree)
    assert transform.config_updates==1,'expected one full config identity update'
    controller=ast.unparse(ctree)+'\n'
    compile(controller,'e192-full-controller','exec');compile(payload['host'],'e192-full-host','exec');compile(worker,'e192-full-worker','exec')
    functions=[n.name for n in ctree.body if isinstance(n,ast.FunctionDef)]
    assert 'main' in functions,'full controller main missing'
    constants=[n.value for n in ast.walk(ctree) if isinstance(n,ast.Constant) and isinstance(n.value,str)]
    reverse_supported=all(trial in constants for trial in ('A2','B2')) and 'reverse' in controller and 'timer_order' in controller
    controller_path=output/'controller_full_e192.py';controller_path.write_text(controller,encoding='utf-8',newline='\n')
    (output/'payload_full_e192.json').write_text(json.dumps(payload),encoding='utf-8')
    report=dict(status='PASS',purpose='E192 full/ABBA CPU adaptation only; no device PASS',world_size=32,num_experts=192,
        host_commands_run=False,npu_workloads_started=False,full_order_supported=reverse_supported,
        full_order=['native-A1','tilexr-B1','tilexr-B2','native-A2'],worker_sha256=FULL_SHA,
        host_sha256=hashlib.sha256(payload['host'].encode()).hexdigest(),controller_sha256=hashlib.sha256(controller.encode()).hexdigest(),
        sdk=proof['sdk'],deadline_replacements=transform.deadlines,config_identity_updates=transform.config_updates,
        functions=functions,summary_json_names=sorted({s for s in constants if s.endswith('.json') and '/' not in s and len(s)<90}),
        native_entry='原生既有MegaMoECase.run_fused full入口；TileXR对应full测试入口，保持E192独立参考',
        limitation='仅CPU适配；尚未实机验证full、ABBA、其他BS或端口；当前GMM窗口不受影响')
    (output/'e192-full-assets-proof.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report),flush=True)


if __name__=='__main__':main()
