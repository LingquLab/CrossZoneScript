"""运行完整矩阵，并在绿区导出完成的测量和 profiling。"""
import json
from pathlib import Path
import sys

import suite
import collect


def main():
    stage=Path('D:/1-code/261209_mega/sentinel32-compare')
    args=stage/'matrix01-args.json'
    args.write_text(json.dumps(dict(phase='matrix',batch='matrix01',resume=True)),encoding='utf-8')
    sys.argv=[str(Path(suite.__file__)),'--args-file',str(args)]
    status=suite.main()
    completed=[]
    for line in (stage/'matrix01-relay.log').read_text(encoding='utf-8').splitlines():
        if not line.startswith('{'):continue
        row=json.loads(line)
        if row.get('ranks')==32 and row.get('phase') in ('perf','profile'):completed.append(row['case'])
    assert len(completed)==len(set(completed))
    if completed:
        args=stage/'matrix01-export02-args.json'
        args.write_text(json.dumps(dict(export_id='matrix01-export02',cases=completed)),encoding='utf-8')
        sys.argv=[str(Path(collect.__file__)),'--args-file',str(args)]
        assert collect.main()==0
        out=stage/'reports/matrix01-export02'
        summary=json.loads((out/'summary.json').read_text(encoding='utf-8'))
        print(json.dumps(dict(stage='MATRIX_RESULTS',completed_runs=len(completed),performance_cases=summary['performance_cases'],
            profiling_cases=summary['profiling_cases'],comparison=summary['comparison'],root=str(out))),flush=True)
    if status:return status
    assert len(completed)==32 and summary['performance_cases']==16 and summary['profiling_cases']==16 and len(summary['comparison'])==8
    print('POD2_COMBINE32_MATRIX_AND_ARTIFACTS_COMPLETE')
    return 0
