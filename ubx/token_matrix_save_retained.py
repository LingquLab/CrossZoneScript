"""保存已结束矩阵项和运行阻塞说明；不启动NPU任务。

Export terminated failure evidence and refresh the operator's local report only.
"""
import argparse
import json
from pathlib import Path

from token_matrix_complete import Matrix
from token_matrix_completion_stats import write_report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    settings = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8-sig'))
    settings['resume'] = True
    matrix = Matrix(settings)
    for case in matrix.state['cases']:
        if case['state'] == 'FAIL' and not case.get('summary'):
            matrix.collect_failure(case)
    matrix.state.update(status='STOPPED', error='Previously passing controls now fail with ACL_ERROR_RT_STREAM_SYNC_TIMEOUT (507046); runtime recovery required before remaining cases.')
    matrix.state['blocker'] = dict(error_code=507046, error_name='ACL_ERROR_RT_STREAM_SYNC_TIMEOUT',
                                   stream_task_type='KERNEL_AIVEC', reset_performed=False,
                                   failed_independent_control='/root/ubx-bs32-ipv4-gid-d21894edc2',
                                   pending_cases=sum(c['state'] == 'PENDING' for c in matrix.state['cases']))
    matrix.save()
    write_report(matrix.output, matrix.state, matrix.rows)
    (matrix.output / 'diagnostics' / 'runtime-blocker.json').write_text(json.dumps(matrix.state['blocker'], indent=2))
    print(json.dumps(dict(status='PASS', operation='save_retained_evidence_only', npu_tasks_launched=False,
                          output_dir=str(matrix.output), report=str(matrix.output / 'README.md'),
                          summary_csv=str(matrix.output / 'summary.csv'),
                          cases_passed=sum(c['state'] == 'PASS' for c in matrix.state['cases']),
                          cases_failed=sum(c['state'] == 'FAIL' for c in matrix.state['cases']),
                          cases_pending=sum(c['state'] == 'PENDING' for c in matrix.state['cases']),
                          saved_case_directories=[c.get('local_case_directory') for c in matrix.state['cases'] if c.get('local_case_directory')])))


if __name__ == '__main__':
    main()
