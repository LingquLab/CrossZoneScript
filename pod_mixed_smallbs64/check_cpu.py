"""Check generated routing, immutable artifact paths and complete group contracts."""
import ast
import json
from pathlib import Path
import sys
import types
from unittest.mock import patch
import mixed_config as cfg
import prepare
import runtime_files


def main():
    files=runtime_files.files()
    for name,code in files.items():ast.parse(code,filename=name)
    assert all(len(hosts)==4 for hosts in cfg.GROUPS.values()) and len(cfg.HOSTS)==12
    assert '7.248.102.58' not in cfg.HOSTS and cfg.PORTS['7.248.102.53']==2222
    constants=types.ModuleType('constants');exec(files['constants.py'],constants.__dict__)
    assert constants.ARTIFACTS['m128']==cfg.ARTIFACT_ROOT+'/m128'
    assert constants.ROOT==cfg.ROOT
    module=types.ModuleType('mixed_controller');module.__file__='/test/runtime/controller.py'
    with patch.dict(sys.modules,constants=constants):exec(files['controller.py'],module.__dict__)
    calls=[]
    def fake(argv,**kwargs):
        calls.append((argv,kwargs.get('input')))
        return types.SimpleNamespace(returncode=0,stdout='{}',stderr='')
    with patch.object(module.subprocess,'run',fake):
        for host in ['7.248.102.53','7.248.102.65','7.248.102.61']:module.collect(host,0,'run-test')
    for (argv,code),host in zip(calls,['7.248.102.53','7.248.102.65','7.248.102.61']):
        assert argv[argv.index('-p')+1]==str(cfg.PORTS[host])
        assert repr(cfg.CONTAINERS[host]) in code
        ast.parse(code)
    assert "MEGAMOE_TEST_MASTER" in files['lease.py'] and "MEGAMOE_TEST_MASTER" in files['launch.py']
    assert "'--master-addr=7.248.102.57'" not in files['launch.py']
    assert "CONTAINERS[host]" in files['run_server.py']
    assert 'test_mega_moe' in files['verify_server.py']
    code=prepare.source({h:'test-container-id' for h in cfg.HOSTS});tree=ast.parse(code)
    install=next(ast.literal_eval(n) for n in ast.walk(tree) if isinstance(n,ast.Constant) and isinstance(n.value,str) and n.value.startswith('import base64,hashlib,json,os,pathlib,subprocess'))
    rendered=install.replace('CONTAINER_VALUE',repr('test')).replace('EXPECTED_ID',repr('id'))
    install_tree=ast.parse(rendered)
    extract=next(ast.literal_eval(n.value) for n in install_tree.body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='extract' for t in n.targets))
    ast.parse(extract)
    assert all(term not in code+rendered+extract for term in ['pip install','setup.py','docker run','docker start','npu-smi'])
    import campaign_server as scheduler
    for mask in range(1<<len(cfg.HOSTS)):
        status={h:bool(mask&(1<<i)) for i,h in enumerate(cfg.HOSTS)}
        pair,hosts=scheduler.choose_pair(cfg.GROUPS,status,mask)
        assert len(pair)==2 and len(hosts)==8 and len(set(hosts))==8
        assert hosts==[h for g in pair for h in cfg.GROUPS[g]]
        idle=[g for g,hs in cfg.GROUPS.items() if all(status[h] for h in hs)]
        if len(idle)>=2:assert set(pair)<=set(idle)
    cleanup=[dict(host=h,active_task_processes=[]) for h in cfg.HOSTS[:8]]
    active=dict(cleanup=cleanup,classification=dict(kind='resource_conflict',retry=True,errors=[],kernel_launch_requested=True))
    assert scheduler.retry_allowed(active,cfg.HOSTS[:8])
    active['classification']['kind']='kernel_execution_failure_suspected'
    assert not scheduler.retry_allowed(active,cfg.HOSTS[:8])
    import run
    ast.parse(run.source())
    emergency=scheduler.EMERGENCY_CLEANUP.replace('RUNTIME_ROOT',repr('/task/runtime')).replace('RUN_ID',repr('exact-run'))
    ast.parse(emergency)
    assert all(x in emergency for x in ['start_ticks','pidfd_send_signal','run not in args'])
    assert not any(x in emergency for x in ['write_text(', 'unlink(', 'rmtree(', 'killpg'])
    print('PASS: complete 32P groups; SSH/container routing; dynamic rendezvous; exact artifact paths; nested offline deployment; no build/install/NPU query')


if __name__=='__main__':
    main()
