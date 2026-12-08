"""从本地环境文档选取同组八节点，检查容器，不启动 NPU。"""
import argparse
import concurrent.futures
import ipaddress
import json
from pathlib import Path

from native_ssh_probe import ProbeError, probe, read_credentials


def main(args):
    _,_,_,allowed=read_credentials(args['credential_file'],args['host'])
    assert len(allowed)==8
    hosts=[args['host']]+sorted(allowed-{args['host']},key=ipaddress.ip_address)
    targets=set(args.get('hosts',hosts))
    assert targets and targets <= allowed
    def one(item):
        node,host=item
        row={'node':node,'host':host}
        try:
            data=probe(dict(host=host,credential_file=args['credential_file'],remote_script='remote_basic_node.py'))
            row.update(data)
        except ProbeError as exc:
            row.update(status='FAIL',reason=str(exc))
        except Exception as exc:
            row.update(status='FAIL',error_type=type(exc).__name__)
        return row
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        nodes=list(pool.map(one,[(i,host) for i,host in enumerate(hosts) if host in targets]))
    report={'scope':'read-only same-group container inventory; no NPU operations','nodes':nodes}
    Path('basic-cluster-inventory.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--args-file',required=True)
    main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8')))
