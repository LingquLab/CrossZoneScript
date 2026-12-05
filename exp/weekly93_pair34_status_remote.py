"""只读查询当前 3/4 双机补测的控制器回执，不启动或重试用例。"""
import json
from pathlib import Path
import time


def main():
    receipt = Path('/home/c00996840/ai/exp/run/scripts/weekly93-ep16-business-pair34-result-retry3.json')
    newer = receipt.with_name(receipt.name.replace('-retry3.json', '-retry4.json'))
    if newer.is_file():
        receipt = newer
    report = dict(status='passed', read_only=True, receipt_found=receipt.is_file(),
                  tests_restarted=False, processes_terminated=False, npu_queries_run=False)
    if receipt.is_file():
        for attempt in range(3):
            try:
                saved = json.loads(receipt.read_text())
                break
            except json.JSONDecodeError:
                if attempt == 2:
                    raise
                time.sleep(0.1)
        assert saved['hosts'] == ['141.61.54.172', '141.61.54.168']
        report['receipt_age_seconds'] = max(0, time.time() - receipt.stat().st_mtime)
        report['controller'] = {key:saved[key] for key in ('run_id', 'stage', 'status', 'tests_started',
            'npu_tests_run', 'consecutive_idle_checks', 'required_idle_checks', 'failed_stage', 'reason',
            'ranks_reported', 'ranks_passed', 'cleanup_completed', 'rank_stages', 'all_16_devices_idle_after',
            'log_dir') if key in saved}
        report['completion_recorded'] = saved['status'] == 'passed' or 'failed_stage' in saved
        report['saved_occupancy'] = [{key:row[key] for key in ('host', 'status', 'safe_to_use', 'devices') if key in row}
                                   for row in saved.get('final_preflight', [])]
        report['saved_node_status'] = [{key:row[key] for key in ('host', 'status', 'stage', 'reason',
            'torchrun_pid', 'torchrun_exit_code', 'forced_kill') if key in row} for row in saved.get('nodes', [])]
    print(json.dumps(report))


if __name__ == '__main__':
    main()
