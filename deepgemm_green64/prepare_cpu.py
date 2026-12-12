"""固定PR3源码与SDK，完成一次共享CPU构建。"""
import argparse,json,pathlib
from session_ssh import SessionSSH
p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);a=p.parse_args();args=json.loads(pathlib.Path(a.args_file).read_text(encoding='utf-8'))
folder=pathlib.Path(__file__).parent
config=dict(root='/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212',work='/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/work',candidate='2ff3f36a450a721cce0439cbf674c31a67ec8a6d',sdk_commit='365cb557d05ffa9d94e5d04b41596d08a3df0385',image_id='sha256:2692371db2e06ba1d4e243ba84159384ef3802c7b23c3fadc5de610114291dda')
assert not args or args.get('candidate',config['candidate'])==config['candidate'],'unexpected_candidate'
code='CONFIG='+repr(config)+'\nCANN_PROBE='+repr((folder/'cann_probe.py').read_text(encoding='utf-8'))+'\nCONTAINER_PREPARE='+repr((folder/'container_prepare.py').read_text(encoding='utf-8'))+'\n'+(folder/'host_prepare.py').read_text(encoding='utf-8')
with SessionSSH(pathlib.Path(a.args_file).parent/'ssh-logs') as ssh:
    result=ssh.run('7.248.102.57',code,'prepare-cpu',timeout=6150)
print(json.dumps(dict(cpu_build=result,npu_workloads_started=False),ensure_ascii=False))
