"""只读压缩 Bridge 保存的混合环境续接结果，不重复设备测试。"""
import argparse
import json
from pathlib import Path
import re


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file', type=Path, help='Bridge 参数文件，只接受空对象，默认无')
    args = parser.parse_args()
    if args.args_file:
        assert json.loads(args.args_file.read_text(encoding='utf-8')) == {}
    base = Path.cwd()
    path = base / 'exp-pr1-resume-smoke8-hybrid-preload-result.json'
    assert path.is_file(), 'missing_saved_resume_result'
    report = json.loads(path.read_text(encoding='utf-8'))
    fields = ('status', 'phase', 'run_id', 'output', 'failed_stage', 'reason', 'error_type',
              'tests_started', 'npu_tests_run', 'torchrun_exit_code', 'ranks_reported', 'ranks_passed',
              'correctness_passed', 'cleanup_completed', 'rank_stages', 'all_8_devices_idle_after',
              'profiled_pair_samples', 'resumed_from')
    compact = {key: report[key] for key in fields if key in report}
    compact['error_excerpt'] = report.get('error_excerpt', [])[:2]
    for field in ('preflight', 'launch_occupancy', 'postflight'):
        if field in report:
            compact[field] = dict(safe_to_use=report[field].get('safe_to_use'),
                                 devices=report[field].get('devices'))
    occupants = report.get('occupants_before_wait', [])
    compact['occupants_before_wait'] = dict(process_count=len({p['pid'] for d in occupants for p in d['processes']}),
        process_names=sorted({p.get('process_name', 'unavailable') for d in occupants for p in d['processes']}),
        owned_pids=sorted({p['pid'] for d in occupants for p in d['processes'] if p.get('belongs_to_this_test') is True}))
    if report.get('reason') == 'read_saved_resume-smoke8-hybrid-preload_log':
        log = base / 'exp-pr1-resume-smoke8-hybrid-preload-180.log'
        if log.is_file() and log.stat().st_size <= 16777216:
            lines = [line[:350] for line in log.read_text(encoding='utf-8', errors='replace').splitlines()
                if re.search(r'Traceback|Error|Exception|failed|deadline', line)
                and not re.search(r'password|secret|Authorization|PRIVATE KEY', line, re.I)]
            compact['transport_diagnostics'] = list(dict.fromkeys(lines))[-4:]
    print(json.dumps(dict(inspection_complete=True, read_only=True, saved_result=compact,
                          tests_restarted=False, processes_terminated=False)))


if __name__ == '__main__':
    main()
