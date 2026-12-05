"""在明确空闲的绿区八机容器中运行实际 EP64 入口，保留宿主映射内的完整证据。"""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys

base=Path(CONFIG['host_base'])
inner=CONFIG['container_base']
run_id=CONFIG['run_id']
result=dict(host=CONFIG['host'],action=CONFIG['action'],run_id=run_id,commit=CONFIG['commit'],status='failed',npu_tests_run=False)
try:
    assert base.is_dir() and not base.is_symlink(),'mapped_base_missing'
    if CONFIG['action'] in ('gate','postflight'):
        inventory=dict(version=1,defaults=dict(devices=list(range(8)),probe_timeout_seconds=12),environments=[dict(name=CONFIG['host'],ssh='local')])
        command=[sys.executable,'-B','-c',CHECKER,'-']
        if CONFIG['action']=='gate': command+=['--wait-timeout','120','--interval','5']
        p=subprocess.run(command,input=json.dumps(inventory),capture_output=True,text=True,timeout=170)
        (base/'logs'/(run_id+'-'+CONFIG['action']+'-occupancy.json')).write_text(p.stdout,encoding='utf-8')
        data=json.loads(p.stdout)
        result.update(safe_to_use=p.returncode==0 and data.get('safe_to_use') is True,summary=data['summary'])
        owned=[]
        for proc in Path('/proc').iterdir():
            if proc.name.isdecimal():
                try:
                    if run_id.encode() in (proc/'cmdline').read_bytes(): owned.append(int(proc.name))
                except (FileNotFoundError,PermissionError): pass
        result['live_owned_pids']=owned
        if CONFIG['action']=='gate' and result['safe_to_use']:
            for name in ('control','jit-cache','cache','tmp','ascend-work'):
                (base/name).mkdir(exist_ok=True)
            profile=base/'control'/(run_id+'.sh')
            profile.write_text('export HCCL_NPU_SOCKET_PORT_RANGE='+shlex.quote(CONFIG['socket_range'])+'\n'+
                'export DG_JIT_CACHE_DIR='+shlex.quote(inner+'/jit-cache')+'\n'+
                'export XDG_CACHE_HOME='+shlex.quote(inner+'/cache')+'\n'+
                'export TMPDIR='+shlex.quote(inner+'/tmp')+'\n'+
                'export ASCEND_WORK_PATH='+shlex.quote(inner+'/ascend-work/'+run_id)+'\n',encoding='utf-8')
        result['status']='passed' if result['safe_to_use'] and not owned else 'failed'
    else:
        source=base/'source'
        actual=subprocess.check_output(['git','-C',str(source),'rev-parse','HEAD'],text=True,timeout=15).strip()
        assert actual==CONFIG['commit'],'candidate_changed_before_run'
        assert not subprocess.check_output(['git','-C',str(source),'status','--porcelain'],text=True,timeout=15).strip(),'candidate_dirty'
        host_output=base/'results'/run_id
        host_output.mkdir()
        container_output=inner+'/results/'+run_id
        command=['bash','scripts/pull_and_run_megamoe_ep64.sh','--clock',str(CONFIG['clock']),'--timer',str(CONFIG['timer']),
            '--worker-container','deepep_test','--clock-lead-us','200000','--output-root',container_output,
            '--env-file',inner+'/control/'+run_id+'.sh','--port',str(CONFIG['port']),'--timeout','1800']
        if CONFIG['mode']=='smoke': command+=['--num-tokens','32']
        elif CONFIG['timer']: command+=['--measure-timer']
        script='cd '+shlex.quote(CONFIG['container_repo'])+' && '+shlex.join(['env','MEGAMOE_GIT_PROXY='+CONFIG['proxy'],
            'GIT_SSL_NO_VERIFY=1','GIT_TERMINAL_PROMPT=0','timeout','-k','20s','1900s',*command])
        log_path=base/'logs'/(run_id+'.log')
        result.update(log=str(log_path),host_output=str(host_output),container_output=container_output,npu_tests_run=True)
        with log_path.open('xb') as log:
            p=subprocess.run(['docker','exec','deepep_test','bash','-lc',script],stdout=log,stderr=log,timeout=1940)
        result['test_exit_code']=p.returncode
        children=list(host_output.glob('megamoe_ep64_*'))
        if len(children)==1:
            output=children[0]
            result.update(host_results=str(output),container_results=container_output+'/'+output.name,
                trace_files=len(list(output.glob('node*/case*/rank*_timer.json'))),
                sample_files=len(list(output.glob('node*/case*/rank*_msprof.csv'))))
            metrics=output/'kernel_distributions.json'
            if metrics.is_file():
                full=json.loads(metrics.read_text())
                result['metrics']=[]
                for case in full['cases']:
                    item=dict(tokens_per_rank=case['tokens_per_rank'],ranks=case['ranks'])
                    for field in ('all_samples','across_rank_range_per_iteration','across_rank_max_per_iteration'):
                        item[field]={key:case[field][key] for key in ('count','min','max','range','p50','p95','p99')}
                    result['metrics'].append(item)
        if p.returncode:
            lines=log_path.read_text(errors='replace').splitlines()
            result['error_excerpt']=[line[:400] for line in lines if any(word in line for word in ('RuntimeError:','AssertionError:','error:','EE9999','E39999'))][:6]
        assert p.returncode==0,'actual_ep64_entry_failed'
        assert len(children)==1,'missing_unique_result_directory'
        result['status']='passed'
except Exception as exc:
    result.update(error_type=type(exc).__name__,reason=str(exc)[:250])
(base/'logs'/(run_id+'-'+CONFIG['action']+'-receipt.json')).write_text(json.dumps(result,indent=2),encoding='utf-8')
print(json.dumps(result))
raise SystemExit(0 if result['status']=='passed' else 1)
