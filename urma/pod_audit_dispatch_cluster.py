"""核对同组八节点的占用和测试部署，输出有界摘要。"""
import argparse
import concurrent.futures
import json
from pathlib import Path
from pod_transport import PodTransport


def main(args):
    work = Path.cwd() / 'dispatch-cluster-audit'
    transport = PodTransport(args, work)
    body = Path(__file__).with_name('remote_audit_dispatch.py').read_text()
    source = 'CONFIG=' + repr(dict(revisions=args['revisions'])) + '\n' + body
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        nodes = list(pool.map(lambda node: transport.call(node, source, 60, 'audit'), range(8)))
    report = dict(scope='read-only eight-node occupancy and deployment audit; no NPU initialization', nodes=nodes,
                  all_64_idle=all(n.get('all_idle', False) for n in nodes))
    (work / 'summary.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report))
    return 0 if all(n.get('status') == 'OBSERVED' for n in nodes) else 2


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    raise SystemExit(main(json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))))
