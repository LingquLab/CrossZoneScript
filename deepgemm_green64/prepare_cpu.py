"""通过绿区PC中转固定源码，再进行一次共享CPU构建。"""
import argparse,hashlib,json,pathlib
from session_ssh import SessionSSH
from offline_sources import prepare
p=argparse.ArgumentParser();p.add_argument('--args-file',required=True);a=p.parse_args();args=json.loads(pathlib.Path(a.args_file).read_text(encoding='utf-8'))
folder=pathlib.Path(__file__).parent;output=pathlib.Path(a.args_file).parent
config=dict(root='/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212',work='/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/work',candidate='2ff3f36a450a721cce0439cbf674c31a67ec8a6d',sdk_commit='365cb557d05ffa9d94e5d04b41596d08a3df0385',image_id='sha256:2692371db2e06ba1d4e243ba84159384ef3802c7b23c3fadc5de610114291dda')
assert not args or args.get('candidate',config['candidate'])==config['candidate'],'unexpected_candidate'
records=prepare(output/'source-git-logs');remote=pathlib.PurePosixPath(config['work'])/'incoming'
with SessionSSH(output/'ssh-logs') as ssh:
    setup='import json,pathlib; p=pathlib.Path('+repr(str(remote))+');p.mkdir(parents=True,exist_ok=True);print(json.dumps(dict(incoming=str(p))))'
    ssh.run('7.248.102.57',setup,'prepare-incoming')
    for index,item in enumerate(records):
        local=pathlib.Path(item['bundle']);target=str(remote/local.name);temporary=target+'.part'
        item['remote_bundle']=target
        verify='import hashlib,json,pathlib; p=pathlib.Path('+repr(target)+'); print(json.dumps(dict(matches=p.is_file() and p.stat().st_size=='+str(item['bytes'])+' and hashlib.sha256(p.read_bytes()).hexdigest()=='+repr(item['sha256'])+')))'
        if ssh.run('7.248.102.57',verify,'check-bundle-'+str(index)).get('matches'):continue
        for attempt in range(1,4):
            try:ssh.upload('7.248.102.57',local,temporary,'upload-'+str(index)+'-'+str(attempt),timeout=600);break
            except RuntimeError:
                if attempt==3:raise
        finalize='import hashlib,json,pathlib; p=pathlib.Path('+repr(temporary)+');assert p.stat().st_size=='+str(item['bytes'])+';assert hashlib.sha256(p.read_bytes()).hexdigest()=='+repr(item['sha256'])+';p.replace('+repr(target)+');print(json.dumps(dict(verified=True)))'
        ssh.run('7.248.102.57',finalize,'verify-bundle-'+str(index))
    config['offline_sources']=records
    print(json.dumps(dict(stage='green_pc_sources_transferred',commits={x['key']:x['commit'] for x in records})),flush=True)
    code='CONFIG='+repr(config)+'\nCANN_PROBE='+repr((folder/'cann_probe.py').read_text(encoding='utf-8'))+'\nOFFLINE_IMPORT='+repr((folder/'offline_import.py').read_text(encoding='utf-8'))+'\nCONTAINER_PREPARE='+repr((folder/'container_prepare.py').read_text(encoding='utf-8'))+'\n'+(folder/'host_prepare.py').read_text(encoding='utf-8')
    result=ssh.run('7.248.102.57',code,'prepare-cpu',timeout=6150)
print(json.dumps(dict(cpu_build=result,npu_workloads_started=False),ensure_ascii=False))
