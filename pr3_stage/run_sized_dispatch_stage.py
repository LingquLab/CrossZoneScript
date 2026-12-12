"""固定SDK11e与718候选，单窗隔离32p URMA Dispatch阶段；不重跑失败full。"""
import argparse
import contextlib
import hashlib
import json
from pathlib import Path
import time

from run_stage_capability_smokes import TEMPLATE_SHA,WORKER_SHA,CANDIDATE,DEADLINE
from run_full_statistics_diagnostic import SDK_COMMIT,SDK_LIBRARY_SHA


def adapt_host(host,sdk):
    changes=[("'--tilexr-source','/opt/pr3/TileXR/source'","'--tilexr-source',"+repr(sdk['sdk_source'])),
        ("'--tilexr-install','/opt/pr3/TileXR/install'","'--tilexr-install',"+repr(sdk['sdk_install'])),
        ("'cd /opt/pr3; '",repr('export LD_LIBRARY_PATH='+sdk['sdk_install']+'/lib64:"$LD_LIBRARY_PATH"; cd /opt/pr3; ')),
        ('seconds=min(1500,','seconds=min(600,')]
    for old,new in changes:
        assert host.count(old)==1,old
        host=host.replace(old,new)
    marker="    (local/'worker.py').write_text(WORKER_CODE)"
    assert host.count(marker)==1
    host=host.replace(marker,"    library=Path(CONFIG['host_publish_dir'])/'sdk-install/lib64/libtile-comm.so'\n    assert hashlib.sha256(library.read_bytes()).hexdigest()==CONFIG['sdk_library_sha256']\n"+marker)
    marker="                        measurement=record['measurement']"
    assert host.count(marker)==1
    checks="""                        assert record['dispatch']=='tilexr-udma-write' and record['dispatch_urma_write_requested'] is True
                        registration=record['domain_registration']
                        assert registration['workspace_bytes']==CONFIG['expected_workspace']
                        assert registration['registration_bytes']>=registration['workspace_bytes']+(4<<20)
                        assert registration['data_capacity_mib']>2044 and registration['registration_bytes']<=2**32-1
"""
    return host.replace(marker,checks+marker)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True,help='显式JSON：op_mode=dispatch/no-combine/dispatch-combine；transport默认mte，dispatch-combine可显式urma6；preflight_only默认false，true仅CPU预检；固定BS1024/T0/T1/C1，09:30截止')
    args=parser.parse_args();config=json.loads(args.args_file.read_text(encoding='utf-8'))
    mode=config.get('op_mode','dispatch');assert mode in ('dispatch','no-combine','dispatch-combine')
    transport=config.get('transport','mte');assert transport in ('mte','urma6')
    assert transport=='mte' or mode=='dispatch-combine'
    assert config.get('deadline_epoch',DEADLINE)==DEADLINE
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    if transport=='urma6':
        failed=runs/'pr3-pod2-sized-dispatch-stage-isolation-20261213/3/execution/dispatch-combine'
        failed_config=json.loads((failed/'active-window.json').read_text(encoding='utf-8'))
        failed_nodes=json.loads((failed/'nodes.json').read_text(encoding='utf-8'))['nodes']
        assert failed_config['run_id']=='ep32-perf-dispatch-combine-mte-R1-0f5b785ccb'
        assert len(failed_nodes)==4 and all(n['status']=='FAIL' and n['exit_code']==1 and n['cleanup_confirmed'] is False for n in failed_nodes)
    if mode!='dispatch':
        required_iteration,required_mode=(1,'dispatch') if mode=='no-combine' else (2,'no-combine')
        passed=json.loads((runs/f'pr3-pod2-sized-dispatch-stage-isolation-20261213/{required_iteration}/execution/sized-stage-summary.json').read_text(encoding='utf-8'))
        assert passed['status']=='PASS' and passed['op_mode']==required_mode and passed['cleanup_confirmed']
        assert passed['candidate']==CANDIDATE and passed['sdk_commit']==SDK_COMMIT and passed['worker_sha256']==WORKER_SHA
    # 前一统计实验已停止于retained；不从仍在运行的窗口接续。
    previous=runs/'pr3-pod2-full-statistics-diagnostic-20261213/1/execution/retained'
    old_config=json.loads((previous/'active-window.json').read_text(encoding='utf-8'))
    old_nodes=json.loads((previous/'nodes.json').read_text(encoding='utf-8'))['nodes']
    assert old_config['run_id']=='ep32-perf-full-mte-R1-df2d5794bd' and old_config['diagnostic_stats_policy']=='retained'
    assert len(old_nodes)==4 and all(n['status']=='FAIL' and n['exit_code']==1 and n['cleanup_confirmed'] is False for n in old_nodes)
    source=(runs/'pr3-pod2-dispatch-mte-pair-20261213/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(source.encode()).hexdigest()==TEMPLATE_SHA
    worker=Path(__file__).with_name('pod2_stage_capability_worker.py').read_text(encoding='utf-8')
    assert hashlib.sha256(worker.encode()).hexdigest()==WORKER_SHA
    marker="mode='dispatch';transport='mte';stages=['dispatch']";assert source.count(marker)==1
    prefix=source[:source.index(marker)]
    prefix=prefix.replace("PAYLOAD['worker']=STAGE_WORKER","STAGE_WORKER=NEW_WORKER\nPAYLOAD['worker']=STAGE_WORKER")
    setup=dict(__name__='sized_stage_setup',__file__=str(output/'setup.py'),NEW_WORKER=worker)
    exec(compile(prefix,'verified-stage-setup','exec'),setup)
    sdk=setup['sdk'];assert sdk['sdk_commit']==SDK_COMMIT and sdk['sdk_library_sha256']==SDK_LIBRARY_SHA
    assert sdk['test_source_commit']=='5823b5e2dfb9c806d015c49d8db3f0d24242cbe1'
    layout=json.loads((runs/'pr3-pod2-dispatch-layout-capacity-20261213/1/execution/layout-capacity.json').read_text(encoding='utf-8'))
    entry=next(r for r in layout['rows'] if r['world_size']==32 and r['capacity']==1024 and r['dispatch'])
    workspace=entry['registration_required_bytes']-(4<<20)
    payload=setup['PAYLOAD'];payload['host']=adapt_host(payload['host'],sdk)
    compile(payload['host'],'sized-stage-host','exec');compile(setup['controller'],'sized-stage-controller','exec')
    if config.get('preflight_only',False):
        print(json.dumps(dict(status='PASS',purpose='sized-dispatch-stage-preflight',op_mode=mode,transport=transport,worker_sha256=WORKER_SHA,
            expected_workspace_bytes=workspace,sdk_commit=SDK_COMMIT,host_adaptation='PASS',npu_workloads_started=False,host_commands_run=False)),flush=True)
        return
    assert time.time()<DEADLINE-360,'deadline too close; do not launch'
    phase=output/mode;phase.mkdir()
    stages={'dispatch':['dispatch'],'no-combine':['dispatch','gmm'],'dispatch-combine':['dispatch','combine']}[mode]
    requested=dict(backend='tilexr',transport=transport,trial='R1',mode=mode,stages=stages,
        dispatch_urma_write=True,batches=[1024],deadline_epoch=DEADLINE,expected_workspace=workspace,
        **{k:sdk[k] for k in ('sdk_commit','sdk_library_sha256','test_source_commit','host_publish_dir')})
    (output/'phase-status.json').write_text(json.dumps(dict(stage='running',mode=mode,dispatch_urma_write=True))+'\n',encoding='utf-8')
    namespace=dict(__name__='sized_stage_window',__file__=str(phase/'script.py'),PAYLOAD=payload,REQUESTED=requested)
    exec(compile(setup['controller'],'sized-stage-controller','exec'),namespace)
    with (phase/'coordinator.log').open('w',encoding='utf-8') as log,contextlib.redirect_stdout(log):namespace['main']()
    window=json.loads((phase/'mode-window-summary.json').read_text(encoding='utf-8'))
    assert window['status']=='PASS' and len(window['cases'])==2 and window['worker_sha256']==WORKER_SHA and window['candidate']==CANDIDATE
    report=dict(status='PASS',world_size=32,op_mode=mode,transport=transport,dispatch_urma_write=True,bs=1024,timers=[0,1],clock=1,
        align_mode='at-first',candidate=CANDIDATE,sdk_commit=SDK_COMMIT,worker_sha256=WORKER_SHA,
        control_dir=window['control_dir'],cleanup_confirmed=True,formal_abba_completed=False,root_cause_closed=False,
        preparation='Each correctness seed and first replay preparation still runs full with statistics enabled outside event',
        scope='Only selected stage; excludes previously failed full; no Native same-algorithm pairing')
    (output/'sized-stage-summary.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    (output/'phase-status.json').write_text(json.dumps(report)+'\n',encoding='utf-8');print(json.dumps(report),flush=True)


if __name__=='__main__':main()
