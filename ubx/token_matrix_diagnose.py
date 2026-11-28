"""只对失败配置打开Host阶段日志，不插入设备同步，不覆盖正式结果。

Run one bounded stage diagnostic with the retained binary and archive all evidence.
"""
import argparse
import json
from pathlib import Path
import uuid

from token_matrix_complete import Matrix
from token_matrix_completion_stats import summarize_case, write_report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    settings = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8-sig'))
    parent = Path(settings['output_dir'])
    primary = json.loads((parent / 'matrix-state.json').read_text(encoding='utf-8'))
    rows = []
    for completed in primary['cases']:
        if completed['state'] == 'PASS':
            summary, items = summarize_case(completed['local_case_directory'], completed['config'])
            completed['summary'] = summary
            rows.extend(items)
    primary['event_includes_sleep'] = False
    (parent / 'matrix-state.json').write_text(json.dumps(primary, indent=2), encoding='utf-8')
    write_report(parent, primary, rows)
    pointer = Path.cwd() / 'ubx-token-matrix-completion-progress.json'
    previous_pointer = pointer.read_bytes() if pointer.is_file() else None
    settings['output_dir'] = str(parent / 'diagnostics' / ('bs64-mt1-stage-' + uuid.uuid4().hex[:10]))
    matrix = Matrix(settings)
    (Path.cwd() / 'ubx-token-matrix-diagnostic-progress.json').write_text(pointer.read_text())
    if previous_pointer is not None:
        pointer.write_bytes(previous_pointer)
    case = dict(bs=settings.get('bs', 64), mt=settings.get('mt', 1), profile=settings.get('profile', 'off'), rounds=4, warmup=2, timeout=90,
                stage_log=True, diagnostic=settings.get('sync_stages', False), state='PENDING', diagnostic_only=True)
    matrix.state['cases'] = [case]
    matrix.state['diagnostic_only'] = True
    matrix.save()
    try:
        matrix.prepare()
        matrix.wait_resources(case)
        try:
            config = matrix.run_case(case)
        except RuntimeError:
            config = case.get('config')
        if config and all(row.get('ranks') for row in case.get('host_results', [])):
            destination = matrix.download_case(config)
            markers = []
            for node in range(2):
                logs = sorted((destination / ('node%d' % node)).glob('rank-*/stderr.log'))
                stages = []
                for log in logs:
                    lines = [line for line in log.read_text(errors='replace').splitlines() if 'UBX_STAGE ' in line]
                    stages.append(dict(rank=log.parent.name, last_marker=lines[-1] if lines else None))
                markers.append(dict(node=node, ranks=stages))
            matrix.state['stage_markers'] = markers
        matrix.state['status'] = 'DIAGNOSTIC_COMPLETE'
        matrix.save()
        print(json.dumps({'status': 'PASS' if case['state'] == 'EXPORT_PENDING' else 'FAIL',
                          'diagnostic_only': True, 'output_dir': str(matrix.output),
                          'host_statuses': [r.get('status') for r in case.get('host_results', [])],
                          'stage_marker_samples': [dict(node=m['node'], ranks=m['ranks'][:2]) for m in matrix.state.get('stage_markers', [])]}))
        return 0 if case['state'] == 'EXPORT_PENDING' else 1
    except Exception as exc:
        matrix.state.update(status='DIAGNOSTIC_ERROR', error_type=type(exc).__name__, error=str(exc))
        matrix.save()
        raise


if __name__ == '__main__':
    raise SystemExit(main())
