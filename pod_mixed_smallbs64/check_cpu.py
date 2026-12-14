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
    print('PASS: complete 32P groups; SSH/container routing; dynamic rendezvous; exact artifact paths; nested offline deployment; no build/install/NPU query')


if __name__=='__main__':
    main()
