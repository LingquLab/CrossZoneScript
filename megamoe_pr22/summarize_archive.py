"""执行归档数值聚合并保存完整逐 rank 结果到绿区。"""
import json
from pathlib import Path

from analyze_archive import ARCHIVE
from common import HOSTS, ROOT, folder, options, remote


def main():
    assert options() == {}
    saved = folder('archive-summary')
    code = Path(__file__).with_name('archive_summary_remote.py').read_text(encoding='utf-8')
    source = 'ARCHIVE=' + repr(ARCHIVE) + '\nROOT=' + repr(ROOT) + '\n' + code
    report = remote(HOSTS[0], source, saved, 480)
    report['saved_report'] = str(saved / 'result.json')
    (saved / 'result.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    # 仅外发所需统计量；逐 rank、逐 family 的完整数据保留在绿区。
    for case in report.get('summaries', []):
        case['phases'] = {name:dict(ranks=v['ranks_present'],events=v['events'],
            span_p50_us=v['span_us']['p50'],span_max_us=v['span_us']['max'],
            union_p50_us=v['union_us']['p50'],busy_lane_p50_us=v['max_lane_union_us']['p50'],
            busy_lane_max_us=v['max_lane_union_us']['max'],longest_interval_us=v['max_interval_us'],
            first_p50_us=v['first_offset_us']['p50'],last_p50_us=v['last_offset_us']['p50'])
            for name,v in case['phases'].items()}
    assert len(json.dumps(report).encode('utf-8')) < 64000, 'outbound_summary_exceeds_budget; full report is saved'
    print(json.dumps(report))
    if report.get('status') != 'passed': raise SystemExit(1)


if __name__ == '__main__':
    main()
