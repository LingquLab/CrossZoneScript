"""获取固定32p候选、直传共享盘，并在65的同名容器中CPU构建。"""
import argparse
import json
from pathlib import Path

from direct_ssh import DirectSSH
from session_ssh import HELPER
from deploy_four_direct import remote_script
from fetch_ep32_source import prepare, CANDIDATE


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True)
    args=parser.parse_args()
    requested=json.loads(args.args_file.read_text(encoding='utf-8'))
    assert requested.get('candidate',CANDIDATE)==CANDIDATE
    folder=Path(__file__).parent
    backup=Path.cwd()/'runs/pr3-verified-backup-unify-fleet-20261212/1/execution/fleet-result.json'
    fleet=json.loads(backup.read_text(encoding='utf-8'))
    assert fleet['backup']['tag']=='deepep-tilexr-pr3:VERIFIED-8P-16P-MTE-CLOS-URMA-20261212'
    assert all(n['container']=='deepep-tilexr-pr3' and n['status']=='running' for n in fleet['containers'])
    config=prepare(args.args_file.parent/'source-logs')
    config['host_work']='/share/c00996840/ai/DeepGEMM-Ascend/pr3-green64-20261212/work/ep32-'+CANDIDATE[:12]
    host='7.248.102.65'
    with DirectSSH(args.args_file.parent/'direct-logs',HELPER) as ssh:
        target=config['host_work']+'/source.tar'
        setup='import json,pathlib; p=pathlib.Path('+repr(config['host_work'])+');p.mkdir(parents=True,exist_ok=True);print(json.dumps(dict(ready=True)))'
        assert ssh.run(host,setup,'prepare-work')['ready']
        check=('import hashlib,json,pathlib; p=pathlib.Path('+repr(target)+');'
               'print(json.dumps(dict(matches=p.is_file() and p.stat().st_size=='+str(config['bytes'])+
               ' and hashlib.sha256(p.read_bytes()).hexdigest()=='+repr(config['archive_sha256'])+')))')
        if not ssh.run(host,check,'check-source')['matches']:
            ssh.upload(host,config['archive'],target+'.part','upload-source')
            finish=('import hashlib,json,pathlib; p=pathlib.Path('+repr(target+'.part')+');'
                    'assert p.stat().st_size=='+str(config['bytes'])+';'
                    'assert hashlib.sha256(p.read_bytes()).hexdigest()=='+repr(config['archive_sha256'])+';'
                    'p.replace('+repr(target)+');print(json.dumps(dict(verified=True)))')
            assert ssh.run(host,finish,'verify-source')['verified']
        prelude='CONFIG='+repr(config)+'\nCPU_BUILD='+repr((folder/'build_ep32_cpu.py').read_text(encoding='utf-8'))+'\n'
        result=ssh.run(host,remote_script((folder/'prepare_ep32_build_host.py').read_text(encoding='utf-8'),prelude),
                       'build-ep32-wheel',timeout=2900)
    (args.args_file.parent/'build-result.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(result),flush=True)
    assert result.get('candidate')==CANDIDATE and result.get('wheel_sha256'),result


if __name__=='__main__':
    main()
