"""仅CPU准备E192 full/ABBA资产；复用原生已有full入口，不查询主机或启动NPU。"""
import argparse
import ast
import hashlib
import json
from pathlib import Path

from bootstrap_ports import adapt_controller as safe_bootstrap_controller
from run_e192_stage_pair import change
from run_queued64_full import BASE_SHA,WORKER_SHA,CANDIDATE
from run_urma_stage_performance import add_prelaunch_diagnostics

FULL_SHA='6dfe1edaba26b46ddb12fbfbe07854fcca5d09a0902c3f00c65375f1f10f48b5'
CURRENT_WHEEL='72d1d44a36522a2a115386644c90f4f99a50f17f6554eba6e2643f4d1a6266b5'
LEGACY_CANDIDATE='6eecf7c3b0dbc57b4468be31de391053ed5d8201'
LEGACY_WHEEL='06ebbfd75e4b999f23614bea103aea27cd3f4375057e9a4e632ede4256b5a81b'


def extract_controller(tree):
    calls=[n.value for n in tree.body if isinstance(n,ast.Expr) and isinstance(n.value,ast.Call)
        and isinstance(n.value.func,ast.Name) and n.value.func.id=='exec']
    assert len(calls)==1,'expected one pinned full controller exec'
    call=calls[0].args[0]
    assert isinstance(call,ast.Call) and isinstance(call.func,ast.Name) and call.func.id=='compile'
    assert isinstance(call.args[0],ast.Constant) and isinstance(call.args[0].value,str),'full controller is not embedded literal'
    return call.args[0].value


class ConfigureFullHost(ast.NodeTransformer):
    def __init__(self):self.counts=dict(timeout=0,worker_write=0,arguments=0,model_validation=0)
    def visit_Assign(self,node):
        self.generic_visit(node)
        if (any(isinstance(t,ast.Name) and t.id=='args' for t in node.targets)
                and isinstance(node.value,ast.List)
                and any(isinstance(e,ast.Constant) and e.value=='--backend' for e in node.value.elts)):
            node.value.elts.extend([ast.Constant(value='--num-experts'),ast.Constant(value='192')])
            self.counts['arguments']+=1
        if (isinstance(node.value,ast.Subscript) and isinstance(node.value.value,ast.Name)
                and node.value.value.id=='record' and isinstance(node.value.slice,ast.Constant)
                and node.value.slice.value=='measurement'):
            checks=ast.parse("assert record['num_experts']==192 and record['experts_per_rank']==6\nassert record['model_variant']=='e192' and record['case']['num_experts']==192\nassert record['requires_same_experts_reference'] is True").body
            self.counts['model_validation']+=1
            return checks+[node]
        return node
    def visit_Call(self,node):
        self.generic_visit(node)
        if not (isinstance(node.func,ast.Attribute) and isinstance(node.func.value,ast.Name)
                and node.func.value.id=='subprocess' and node.func.attr=='run' and node.args):return node
        command_lists=[x for x in ast.walk(node.args[0]) if isinstance(x,ast.List)
            and any(isinstance(e,ast.Constant) and e.value=='/usr/bin/timeout' for e in x.elts)]
        if not command_lists:return node
        assert len(command_lists)==1,'full timeout command ambiguous'
        command=command_lists[0]
        limits=[i for i,e in enumerate(command.elts) if isinstance(e,ast.Constant) and e.value=='1800s']
        assert len(limits)==1,'pinned full timeout executable limit changed'
        assert any(isinstance(e,ast.Constant) and e.value=='20s' for e in command.elts),'kill grace changed'
        outer=[k for k in node.keywords if k.arg=='timeout']
        assert len(outer)==1 and isinstance(outer[0].value,ast.Constant) and outer[0].value.value==1840,'pinned full subprocess timeout changed'
        command.elts[limits[0]]=ast.parse("str(CONFIG['window_seconds'])+'s'",mode='eval').body
        outer[0].value=ast.parse("CONFIG['window_seconds']+40",mode='eval').body
        self.counts['timeout']+=1
        return node
    def visit_Expr(self,node):
        self.generic_visit(node)
        call=node.value
        if (isinstance(call,ast.Call) and isinstance(call.func,ast.Attribute) and call.func.attr=='write_text'
                and len(call.args)>0 and isinstance(call.args[0],ast.Name) and call.args[0].id=='WORKER_CODE'):
            check=ast.parse("library=Path(CONFIG['host_publish_dir'])/'sdk-install/lib64/libtile-comm.so'\nassert hashlib.sha256(library.read_bytes()).hexdigest()==CONFIG['sdk_library_sha256']").body
            self.counts['worker_write']+=1
            return check+[node]
        return node
    def visit_Compare(self,node):
        self.generic_visit(node)
        if (isinstance(node.left,ast.Subscript) and isinstance(node.left.value,ast.Name)
                and node.left.value.id=='record' and isinstance(node.left.slice,ast.Constant)
                and node.left.slice.value=='case' and len(node.ops)==1 and isinstance(node.ops[0],ast.Eq)
                and isinstance(node.comparators[0],ast.Name) and node.comparators[0].id=='case'):
            node.comparators[0]=ast.parse('dict(case,num_experts=192)',mode='eval').body
        return node


def adapt_full_host(host,sdk):
    host=host.replace(LEGACY_CANDIDATE,CANDIDATE)
    host=host.replace(LEGACY_CANDIDATE[:12],CANDIDATE[:12])
    host=host.replace(LEGACY_WHEEL,CURRENT_WHEEL)
    for old,new in [
        ("'--tilexr-source','/opt/pr3/TileXR/source'","'--tilexr-source',"+repr(sdk['sdk_source'])),
        ("'--tilexr-install','/opt/pr3/TileXR/install'","'--tilexr-install',"+repr(sdk['sdk_install'])),
        ("'cd /opt/pr3; '",repr('export LD_LIBRARY_PATH='+sdk['sdk_install']+'/lib64:"$LD_LIBRARY_PATH"; cd /opt/pr3; '))]:
        host=change(host,old,new)
    marker="        before=helpers.occupancy()\n        assert all(v=='idle' for v in before.values())"
    if marker in host:host=add_prelaunch_diagnostics(host)
    transform=ConfigureFullHost();tree=transform.visit(ast.parse(host));ast.fix_missing_locations(tree)
    assert all(n==1 for n in transform.counts.values()),'full host adaptation boundaries: '+str(transform.counts)
    return ast.unparse(tree)+'\n',transform.counts


class ConfigureFull(ast.NodeTransformer):
    def __init__(self):self.deadlines=0;self.config_updates=0;self.identities=0;self.ready_wheel_checks=0
    def visit_Assign(self,node):
        self.generic_visit(node)
        for target,old,new in [('CANDIDATE',LEGACY_CANDIDATE,CANDIDATE),('WHEEL',LEGACY_WHEEL,CURRENT_WHEEL)]:
            if any(isinstance(t,ast.Name) and t.id==target for t in node.targets):
                assert isinstance(node.value,ast.Constant) and node.value.value==old,'pinned legacy identity changed: '+target
                node.value=ast.Constant(value=new);self.identities+=1
        if any(isinstance(t,ast.Name) and t.id=='DEADLINE' for t in node.targets) and isinstance(node.value,ast.Constant) and type(node.value.value) is int:
            node.value=ast.parse("REQUESTED['deadline_epoch']",mode='eval').body;self.deadlines+=1
        return node
    def visit_Assert(self,node):
        self.generic_visit(node)
        text=ast.unparse(node.test)
        if 'ready' in text and 'CANDIDATE' in text and 'HOSTS' in text:
            node.test=ast.BoolOp(op=ast.And(),values=[node.test,ast.parse("all(n['wheel_sha256']==WHEEL for n in ready)",mode='eval').body])
            self.ready_wheel_checks+=1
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
    p.add_argument('--args-file',type=Path,required=True,help='显式JSON必须包含ready_snapshot：本会话新建的current-ready.json相对路径；仅读pinned模板和四机当前版本证明，生成独立full/ABBA资产；无主机命令、无NPU、不改安装包或旧就绪清单。')
    args=p.parse_args();config=json.loads(args.args_file.read_text(encoding='utf-8'))
    assert set(config)=={'ready_snapshot'}
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    ready_path=(Path.cwd()/config['ready_snapshot']).resolve()
    assert ready_path.is_relative_to(runs.resolve()) and ready_path.name=='current-ready.json'
    ready=json.loads(ready_path.read_text(encoding='utf-8'))
    assert [n['host'] for n in ready]==['7.248.102.'+str(i) for i in range(65,69)]
    assert all(n['status']=='ready' and n['candidate']==CANDIDATE and n['wheel_sha256']==CURRENT_WHEEL for n in ready)
    assert all(n['host_extension_sha256']=='219437f600bfbc449ceb9a522c4899dcc2aca4cc95a193ff95546bad4f11370d' for n in ready)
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
    payload['worker']=worker;payload['host'],host_counts=adapt_full_host(payload['host'],proof['sdk'])
    original=extract_controller(tree)
    (output/'full-controller-original.py').write_text(original,encoding='utf-8',newline='\n')
    controller=safe_bootstrap_controller(original,12)
    legacy_ready='runs/pr3-pod2-container-full-prepare-20261212/2/execution/pod2-containers-ready.json'
    assert controller.count(legacy_ready)==1,'legacy ready snapshot binding unavailable'
    controller=controller.replace(legacy_ready,ready_path.relative_to(Path.cwd().resolve()).as_posix())
    if "run_id='ep32-perf-full-'" in controller:
        controller=change(controller,"run_id='ep32-perf-full-'","run_id='ep32-e192-perf-full-'")
    else:
        assert controller.count('ep32-perf-full-')==1,'full run prefix missing or ambiguous'
        controller=controller.replace('ep32-perf-full-','ep32-e192-perf-full-')
    transform=ConfigureFull();ctree=transform.visit(ast.parse(controller));ast.fix_missing_locations(ctree)
    assert transform.config_updates==1 and transform.identities==2 and transform.ready_wheel_checks==1,'full candidate/wheel/ready identity update incomplete'
    controller=ast.unparse(ctree)+'\n'
    controller=controller.replace(LEGACY_CANDIDATE[:12],CANDIDATE[:12])
    assert LEGACY_CANDIDATE[:12] not in controller and LEGACY_WHEEL not in controller
    compile(controller,'e192-full-controller','exec');compile(payload['host'],'e192-full-host','exec');compile(worker,'e192-full-worker','exec')
    functions=[n.name for n in ctree.body if isinstance(n,ast.FunctionDef)]
    assert 'main' in functions,'full controller main missing'
    constants=[n.value for n in ast.walk(ctree) if isinstance(n,ast.Constant) and isinstance(n.value,str)]
    reverse_supported=all(trial in constants for trial in ('A2','B2')) and 'reverse' in controller and 'timer_order' in controller
    controller_path=output/'controller_full_e192.py';controller_path.write_text(controller,encoding='utf-8',newline='\n')
    (output/'payload_full_e192.json').write_text(json.dumps(payload),encoding='utf-8')
    report=dict(status='PASS',purpose='E192 full/ABBA CPU adaptation only; no device PASS',world_size=32,num_experts=192,
        host_commands_run=False,npu_workloads_started=False,full_order_supported=reverse_supported,
        candidate=CANDIDATE,wheel_sha256=CURRENT_WHEEL,identity_replacements=transform.identities,
        ready_snapshot=ready_path.relative_to(Path.cwd().resolve()).as_posix(),
        ready_snapshot_sha256=hashlib.sha256(ready_path.read_bytes()).hexdigest(),ready_wheel_checks=transform.ready_wheel_checks,
        full_order=['native-A1','tilexr-B1','tilexr-B2','native-A2'],worker_sha256=FULL_SHA,
        host_sha256=hashlib.sha256(payload['host'].encode()).hexdigest(),controller_sha256=hashlib.sha256(controller.encode()).hexdigest(),
        sdk=proof['sdk'],host_adaptation_counts=host_counts,deadline_replacements=transform.deadlines,config_identity_updates=transform.config_updates,
        functions=functions,summary_json_names=sorted({s for s in constants if s.endswith('.json') and '/' not in s and len(s)<90}),
        native_entry='原生既有MegaMoECase.run_fused full入口；TileXR对应full测试入口，保持E192独立参考',
        limitation='仅CPU适配；尚未实机验证full、ABBA、其他BS或端口；当前GMM窗口不受影响')
    (output/'e192-full-assets-proof.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report),flush=True)


if __name__=='__main__':main()
