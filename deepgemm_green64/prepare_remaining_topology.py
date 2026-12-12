"""仅以CPU解析固定SDK，准备67和68的任务拓扑。"""
import argparse
import concurrent.futures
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
    code=Path(__file__).with_name('prepare_node_topology.py').read_text(encoding='utf-8')
    with DirectSSH(args.args_file.parent/'direct-logs',HELPER) as ssh:
        def prepare(host):
            prelude=('HOST='+repr(host)+'\nROOTINFO_FILTER='+repr(inspect.getsource(filter_ipv4))+
                     '\nPARSER_BLOBS='+repr(PARSER_BLOBS)+'\nROOTINFO_CPP='+repr(PROBE)+'\n')
            return ssh.run(host,remote_script(code,prelude),'topology-'+host.rsplit('.',1)[1],timeout=300)
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            nodes=list(pool.map(prepare,['7.248.102.67','7.248.102.68']))
    (args.args_file.parent/'topologies.json').write_text(json.dumps(nodes,indent=2))
    print(json.dumps(dict(nodes=nodes,npu_workloads_started=False)),flush=True)
    assert all(r.get('topology_verified') and r['status']=='queried' for r in nodes),nodes


if __name__=='__main__':
    main()
