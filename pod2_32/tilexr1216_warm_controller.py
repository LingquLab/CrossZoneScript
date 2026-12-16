"""保留冷启动失败，单独运行未改的历史 warmup benchmark。"""
import json

import tilexr_reduce1216_controller as suite
from node_tilexr_reduce1216 import CONTROLS, PIN

REPORT = suite.ROOT / 'tilexr1216/reports/warm-run01'


def cold_evidence():
    original = json.loads((suite.REPORT / 'progress.json').read_text())
    org = [row for row in original if row['variant']=='original' and row['phase']=='correctness']
    assert len(org)==1 and org[0]['revision']==CONTROLS['original'] and org[0]['output_checked']
    case = 'sentinel-32p-bs256-tilexr1216-correctness-mte'
    failed = json.loads((suite.REPORT / (case+'-results.json')).read_text())
    assert len(failed)==4 and any(row.get('status')=='FAIL' for row in failed)
    errors = [error for row in failed for error in row.get('diagnostics',[]) if 'OUTPUT_CHECK_FAILED' in error]
    controls = []
    report = suite.ROOT / 'tilexr1216/reports/packet-controls'
    for kind, pin in (('oldcontrol',CONTROLS['sentinel']),('newcontrol',PIN)):
        nodes = []
        for node in (65,66,67,68):
            lines = (report/(kind+'-node'+str(node)+'.log')).read_text().splitlines()
            rows = [json.loads(line) for line in lines if line.startswith('{')]
            assert len(rows)==1 and rows[0]['revision']==pin and rows[0]['node']==node
            row = rows[0]
            assert row['temporary_mounts']==0
            checks = [{key:sample[key] for key in ('rank','iteration','bank','mismatch','nan','tail_mismatch')}
                      for sample in row.get('samples',[])]
            nodes.append(dict(node=node,status=row['status'],inner_exit=row['inner_exit'],
                              snapshots=row['snapshots'],output_checks=checks))
        assert any(row['status']=='FAIL' and row['snapshots']>0 and
                   any(check['mismatch'] or check['nan'] or check['tail_mismatch'] for check in row['output_checks'])
                   for row in nodes), 'BOUND_PACKET_OUTPUT_FAILURE_REQUIRED'
        controls.append(dict(kind=kind,revision=pin,nodes=nodes,status='FAIL'))
    return dict(original_cold_status='PASS',sentinel_cold_status='FAIL',
        sentinel_revision=PIN,original_revision=CONTROLS['original'],first_failure_case=case,
        first_output_errors=errors[:4],output_failure_evidence='revision-bound packet diagnostic records',packet_controls=controls,
        interpretation='Cold failure also reproduced on old Sentinel; common root cause not proven; arrival predicate unchanged')


def main():
    marker=suite.ROOT/'tilexr1216/PERFORMANCE.PAUSED'
    if marker.exists():
        print(json.dumps(dict(stage='PERFORMANCE_PAUSED_BY_USER',marker=str(marker))),flush=True)
        return 0
    evidence = cold_evidence()
    REPORT.mkdir(parents=True,exist_ok=True)
    path = REPORT / 'cold-validation-status.json'
    if path.exists():
        assert json.loads(path.read_text())==evidence
    else:
        path.write_text(json.dumps(evidence,indent=2))
    print(json.dumps(dict(stage='PRESERVED_COLD_CORRECTNESS_FAILURE',original='PASS',sentinel='FAIL',
                          revisions=suite.PINS,evidence_file=str(path))),flush=True)
    cases = [row for row in suite.configurations() if row['phase'] in ('profile','perf')]
    assert len(cases)==8
    suite.configurations = lambda: cases
    suite.REPORT = REPORT
    return suite.main(test_script='original matrix01 warmup benchmark only; known org/old/new cold evidence preserved in cold-validation-status.json')


if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception as error:
        print(json.dumps(dict(stage='TILEXR_REDUCE_CONTROLLER_ERROR',error=type(error).__name__,detail=str(error)[:350])),flush=True)
        raise SystemExit(1)
