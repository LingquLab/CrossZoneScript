"""同步已确认的宿主源码到同名容器路径并构建主节点 native。"""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from common import CONTAINER, HOSTS, REVISION, ROOT, folder, options, remote


def main():
    assert options() == {}
    saved = folder('sync-containers')
    code = Path(__file__).with_name('sync_container_remote.py').read_text(encoding='utf-8')

    def sync(host):
        constants = dict(HOST=host, ROOT=ROOT, CONTAINER=CONTAINER, REVISION=REVISION)
        source = '\n'.join(k + '=' + repr(v) for k, v in constants.items()) + '\n' + code
        return remote(host, source, saved, 200)

    with ThreadPoolExecutor(max_workers=8) as pool:
        nodes = list(pool.map(sync, HOSTS))
    report = dict(phase='container_source_and_native', revision=REVISION, nodes=nodes,
                  npu_workloads_started=False, saved_report=str(saved / 'result.json'))
    if all(row.get('status') == 'passed' for row in nodes):
        build = Path(__file__).with_name('build_native_remote.py').read_text(encoding='utf-8')
        constants = dict(HOST=HOSTS[0], HOSTS=HOSTS, ROOT=ROOT, CONTAINER=CONTAINER, REVISION=REVISION)
        source = '\n'.join(k + '=' + repr(v) for k, v in constants.items()) + '\n' + build
        report['native'] = remote(HOSTS[0], source, saved, 1000)
    (saved / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))
    if not all(row.get('status') == 'passed' for row in nodes) or report.get('native', {}).get('status') != 'passed':
        raise SystemExit(1)


if __name__ == '__main__':
    main()
