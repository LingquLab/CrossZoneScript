"""只读重验第二轮已完成的Native采样；原执行FAIL及文件保持不变。"""
import argparse
import ast
import concurrent.futures
import hashlib
import json
from pathlib import Path

import run_stage_capability_smokes as driver

RUN_ID='ep32-perf-dispatch-combine-urma6p2-A1-664c45aed9'


class ReadOnlyValidation(ast.NodeTransformer):
    def __init__(self):self.removed=[]
    def visit_Expr(self,node):
        call=node.value
        if isinstance(call,ast.Call) and isinstance(call.func,ast.Attribute) and call.func.attr in ('mkdir','copyfile'):
            self.removed.append(call.func.attr)
            return None
        return self.generic_visit(node)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True,help='Bridge显式参数；purpose=native-saved-revalidation')
    args=parser.parse_args();assert json.loads(args.args_file.read_text(encoding='utf-8'))['purpose']=='native-saved-revalidation'
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    source=(runs/'pr3-pod2-dispatch-mte-pair-20261213/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(source.encode()).hexdigest()==driver.TEMPLATE_SHA
    worker=Path(__file__).with_name('pod2_stage_capability_worker.py').read_text(encoding='utf-8')
    assert hashlib.sha256(worker.encode()).hexdigest()==driver.WORKER_SHA
    marker="mode='dispatch';transport='mte';stages=['dispatch']";prefix=source[:source.index(marker)]
    prefix=prefix.replace("PAYLOAD['worker']=STAGE_WORKER","STAGE_WORKER=NEW_WORKER\nPAYLOAD['worker']=STAGE_WORKER")
    setup=dict(__name__='native_revalidation_setup',__file__=str(output/'setup.py'),NEW_WORKER=worker)
    exec(compile(prefix,'verified-stage-setup','exec'),setup)
    host=driver.adapt_host(setup['PAYLOAD']['host']);tree=ast.parse(host)
    main=next(n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name=='main')
    branches=[n for n in ast.walk(main) if isinstance(n,ast.If) and ast.unparse(n.test)=='process.returncode == 0']
    assert len(branches)==1
    validation=ast.Module(body=branches[0].body,type_ignores=[])
    transform=ReadOnlyValidation();validation=transform.visit(validation);ast.fix_missing_locations(validation)
    assert sorted(transform.removed)==['copyfile','mkdir'],transform.removed
    validate_source=ast.unparse(validation);compile(validate_source,'saved-native-validation','exec')
    active=runs/'pr3-pod2-auto-ports-phase-capability-20261213/2/execution/dispatch-combine/A1/active-window.json'
    config=json.loads(active.read_text(encoding='utf-8'))
    assert config['run_id']==RUN_ID and config['backend']=='native' and config['ports']=='auto' and config['phase_trace']
    assert config['candidate']==driver.CANDIDATE and config['worker_sha256']==driver.WORKER_SHA
    assert config['timer_order']==[0,1] and len(config['plan'])==1 and config['plan'][0]['tokens']==32
    remote='''import hashlib,json,types
from pathlib import Path
local=Path('/run/deepep-tilexr-pr3/out')/CONFIG['run_id'];node=CONFIG['node'];collected=Path(CONFIG['control'])/f'node{node}'
assert hashlib.sha256((local/'worker.py').read_bytes()).hexdigest()==CONFIG['worker_sha256']
report={};records_capture={}
exec(compile(VALIDATION,'saved-native-validation','exec'),globals())
assert report['ranks_verified']==8 and report['cases_verified']==2 and report['cleanup_confirmed']
references={}
for case in CONFIG['plan']:
 for timer in CONFIG['timer_order']:
  name=case['id']+'-t'+str(timer);references[name]={}
  for rank in range(node*8,(node+1)*8):
   path=local/'samples'/name/f'rank{rank:04d}_benchmark.json';row=json.loads(path.read_text())
   trace=row['phase_trace'];assert trace['aligned_clock_coordinates']=='rank0'
   trace_file=path.parent/'phase-trace'/'case000_bs32'/trace['file']
   assert trace_file.is_file() and json.loads(trace_file.with_suffix('.json').read_text())==trace
   references[name][str(rank)]=row['comparison_reference']
resources=types.ModuleType('resources');exec(compile(RESOURCE,'read-only-resources','exec'),resources.__dict__)
state=resources.snapshot()
assert state['all_idle'] and not state['controller_pids'] and not state['controller_scan_uncertain'],'devices not currently idle'
print(json.dumps(dict(status='PASS',ranks_verified=8,cases_verified=2,cleanup_confirmed=True,all_idle=True,references=references,original_window_status='FAIL',read_only=True,npu_workloads_started=False)),flush=True)
'''
    from direct_ssh import DirectSSH
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    with DirectSSH(output/'read-only-logs',HELPER) as ssh:
        def query(item):
            node,address=item
            prelude='CONFIG='+repr(dict(config,node=node,host=address))+'\nVALIDATION='+repr(validate_source)+'\nRESOURCE='+repr(setup['PAYLOAD']['resource'])+'\n'
            return ssh.run(address,remote_script(remote,prelude),'saved-native-validation-'+str(node),timeout=50)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:nodes=list(pool.map(query,enumerate(config['hosts'])))
    assert len(nodes)==4 and all(n.get('status')=='PASS' and n['cleanup_confirmed'] and n['all_idle'] for n in nodes),nodes
    references={}
    for node in nodes:
        for name,rows in node['references'].items():references.setdefault(name,{}).update(rows)
    assert len(references)==2 and all(len(rows)==32 for rows in references.values())
    digest=hashlib.sha256((json.dumps(references,sort_keys=True,indent=2)+'\n').encode()).hexdigest()
    window=dict(status='PASS',backend='native',trial='A1',transport='urma6p2',control_dir=config['control'],
        candidate=config['candidate'],worker_sha256=config['worker_sha256'],cases=[dict(bs=32,timer=t) for t in (0,1)],
        reference_evidence_sha256=digest,validation_origin='saved_native_revalidation',original_window_status='FAIL',
        original_worker_exit_code='not independently preserved',npu_workloads_started=False)
    report=dict(status='PASS',read_only=True,npu_workloads_started=False,all_ranks_validated=32,cleanup_confirmed=True,
        validation='All original Host checks rerun with corrected auto strategy; source copy/mkdir omitted only',
        original_files_modified=False,original_window_status='FAIL',window=window)
    (output/'native-revalidation-summary.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report),flush=True)


if __name__=='__main__':main()
