"""并行八机只读预检；完整输出留在当前绿区会话目录。"""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path

from common import CONTAINER, HOSTS, ROOT, folder, options, remote


def main():
    assert options() == {}, 'preflight_accepts_no_mutation_options'
    saved = folder('preflight')
    root = Path(__file__).resolve().parent
    checker = (root / 'check_npu_status.py').read_text(encoding='utf-8')
    code = (root / 'preflight_remote.py').read_text(encoding='utf-8')

    def inspect(host):
        constants = dict(HOST=host, ROOT=ROOT, CONTAINER=CONTAINER, CHECKER=checker)
        source = '\n'.join(k + '=' + repr(v) for k, v in constants.items()) + '\n' + code
        return remote(host, source, saved, timeout=125)

    with ThreadPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(inspect, HOSTS))
    report = dict(phase='pr22_preflight', read_only=True, nodes=rows,
                  all_64_devices_idle=all(row.get('safe_to_use') is True for row in rows),
                  npu_workloads_started=False, saved_report=str(saved / 'result.json'))
    (saved / 'result.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
    print(json.dumps(report))


if __name__ == '__main__':
    main()
