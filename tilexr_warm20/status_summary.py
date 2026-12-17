"""将本地矩阵 checkpoint 转成受长度约束的状态摘要，不导出嵌套记录或日志。"""


def summarize(suite):
    resumed = suite.get('resumed_at', 0)
    rows = []
    after_resume = 0
    for case in suite['cases']:
        attempts = case.get('attempts', [])
        latest = attempts[-1] if attempts else {}
        after_resume += sum(a.get('started', 0) > resumed for a in attempts) if resumed else 0
        record = case.get('result', {})
        rows.append(dict(name=case['name'], status=case['status'], attempts=len(attempts),
                         hosts=latest.get('hosts', []), last_phase=latest.get('phase'),
                         last_started=latest.get('started'), last_ended=latest.get('ended'),
                         npu_started=latest.get('npu_started', False),
                         cleanup_confirmed=bool(record.get('cleanup')) and all(r.get('owned_remaining') == 0 for r in record['cleanup'])))
    return dict(phase=suite['phase'], revision=suite['revision'], passed=sum(c['status'] == 'PASS' for c in suite['cases']),
                error_type=suite.get('error_type'), error=str(suite.get('error', ''))[:200],
                resumed_at=resumed, attempts_after_resume=after_resume,
                running_cases=[c['name'] for c in suite['cases'] if c['status'] == 'RUNNING'], cases=rows)
