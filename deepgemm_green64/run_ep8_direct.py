"""准备65本机RootInfo，空闲确认后执行一次已授权的8p功能校验。"""
import argparse
import inspect
import json
from pathlib import Path

from direct_ssh import DirectSSH
from session_ssh import HELPER
from deploy_four_direct import remote_script
from prepare_clos_rootinfo import filter_ipv4, PARSER_BLOBS, PROBE


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True)
    args=parser.parse_args()
    folder=Path(__file__).parent
    host='7.248.102.65'
    prelude=('HOST='+repr(host)+'\nROOTINFO_FILTER='+repr(inspect.getsource(filter_ipv4))+
             '\nPARSER_BLOBS='+repr(PARSER_BLOBS)+'\nROOTINFO_CPP='+repr(PROBE)+'\n')
    with DirectSSH(args.args_file.parent/'direct-logs',HELPER) as ssh:
        topology=ssh.run(host,remote_script((folder/'prepare_node_topology.py').read_text(encoding='utf-8'),prelude),
                         'rootinfo',timeout=300)
        (args.args_file.parent/'rootinfo.json').write_text(json.dumps(topology,indent=2))
        assert topology.get('topology_verified') and topology['status']=='queried',topology
        result=ssh.run(host,remote_script((folder/'smoke8_host.py').read_text(encoding='utf-8')),
                       'ep8-full-mte',timeout=1100)
    (args.args_file.parent/'ep8-result.json').write_text(json.dumps(result,indent=2))
    print(json.dumps(dict(topology=topology,ep8=result)),flush=True)
    assert result['status']=='PASS',result


if __name__=='__main__':
    main()
