# Copyright (c) 2026 TileXR Project.
# 复用已验证的 tssh 和 deploy 身份，只读核对用户指定实验机的既有配置。
import argparse
import json
import os
from pathlib import Path
import subprocess

parser=argparse.ArgumentParser()
parser.add_argument('--args-file',required=True)
args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
assert args.get('target')=='root79'
root=Path.cwd()
entry=root/'candidate/tools/tssh/tssh.cmd'
config=root/'root79-inventory.json'
wrapper=root/'deploy-identity-ssh.cmd'
assert entry.is_file() and config.is_file() and wrapper.is_file()
command=[str(entry),'-c',str(config),'-C','root79','--ssh',str(wrapper),
         '--connect-timeout','8','--timeout','45','-I','--','python3','-']
assert args.get('action','inventory') in ('inventory','readiness','topology_audit')
script_name={'readiness':'lab_readiness_remote.py','topology_audit':'lab_topology_audit_remote.py'}.get(args.get('action'),'lab_inventory_remote.py')
script=Path(__file__).with_name(script_name).read_text(encoding='utf-8')
result=subprocess.run([os.environ.get('COMSPEC','cmd.exe'),'/d','/c']+command,
                      input=script,capture_output=True,text=True,timeout=60)
for line in result.stdout.splitlines():
    try:
        record=json.loads(line)
    except ValueError:
        continue
    if isinstance(record,dict) and record.get('stage') in ('lab_existing_configuration','hccl_dependencies','lab_rootinfo_references','lab_topology_shape','lab_retained_index_shape','lab_readiness','lab_topology_audit'):
        print(json.dumps(record,ensure_ascii=False),flush=True)
assert result.returncode==0,'Read-only lab configuration lookup failed'
