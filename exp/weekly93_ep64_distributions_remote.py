"""只读计算已验证 EP64 全部正式样本的分位数和极差，不查询或运行 NPU。"""
import concurrent.futures
import datetime
import json
from pathlib import Path
import subprocess

ROOT = Path('/home/c00996840/ai/exp')
HOSTS = ['141.61.54.180', '141.61.54.176', '141.61.54.172', '141.61.54.168',
         '141.61.54.220', '141.61.54.216', '141.61.54.212', '141.61.54.208']


def main():
    validated = json.loads((ROOT / 'run/scripts/weekly93-ep64-completed-validation-result.json').read_text())
    assert validated['status'] == 'passed' and validated['original_samples_revalidated']
    assert validated['run_id'] == 'dispatch-ab-ep64-weekly93-20261205_121513'
    folder = ROOT / 'run/scripts' / ('weekly93-ep64-distributions-' + datetime.datetime.now().strftime('%Y%m%d_%H%M%S'))
    folder.mkdir()
    def one(pair):
        index, host = pair
        argv = ['python3', '-B', '-'] if index == 0 else ['ssh', '-T', '-o', 'BatchMode=yes',
            '-o', 'ConnectTimeout=10', 'root@' + host, 'python3 -B -']
        source = 'SAMPLES_ONLY=True\nNODE_INDEX=' + repr(index) + '\n' + NODE_SOURCE
        with (folder / (host + '.log')).open('xb') as log:
            p = subprocess.run(argv, input=source.encode(), stdout=subprocess.PIPE, stderr=log, timeout=45)
            log.write(p.stdout)
        assert p.returncode == 0, 'saved_rank_read_failed'
        row = json.loads(p.stdout)
        assert row['status'] == 'passed' and row['run_id'] == validated['run_id'] and row['node_index'] == index
        return row['ranks']
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        ranks = [r for rows in pool.map(one, enumerate(HOSTS)) for r in rows]
    rebuilt = aggregate_dispatch(ranks, 64, 20)
    original = json.loads(Path(validated['metrics_file']).read_text())
    assert json.loads(json.dumps(rebuilt)) == original, 'saved_metrics_changed'
    report = dict(status='passed', read_only=True, run_id=validated['run_id'],
        quantile_method='linear_interpolation_at_(n-1)*q', distribution=summarize_distributions(ranks, rebuilt),
        context=rebuilt['context'], performance_scope=validated['performance_scope'],
        measured_pair_samples=2560, samples_per_mode=1280, metrics_file=validated['metrics_file'],
        tests_restarted=False, npu_queries_run=False, log_dir=str(folder))
    (folder / 'distributions.json').write_text(json.dumps(report, indent=2))
    print(json.dumps(report))


if __name__ == '__main__':
    main()
