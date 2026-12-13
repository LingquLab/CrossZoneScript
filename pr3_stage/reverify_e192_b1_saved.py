"""修正固定worker记录契约后只读复验B1；不重跑、不改原FAIL及原始记录。"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

from run_e192_full_window import BATCHES,CANDIDATE,FULL_SHA,READY_TASK


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--args-file',type=Path,required=True,help='显式空JSON；固定B1 full-window/4及A1/3，要求先前cleanup证据和同算法384份指纹审计通过；用固定源码证明缺失align_mode记录契约，并只读重验全部原记录。新任务独立保存验收摘要，不重跑NPU、不改原FAIL/原样本。')
    args=p.parse_args();assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    previous=runs/'pr3-pod2-e192-full-window-20261213/4/execution'
    state=json.loads((previous/'e192-full-state.json').read_text(encoding='utf-8'))
    assert state['stage']=='STOPPED_WITHOUT_VERIFIED_PASS' and state['active_window_exists']
    evidence=json.loads((runs/'pr3-pod2-e192-b1-record-evidence-20261214/1/execution/e192-b1-record-evidence.json').read_text(encoding='utf-8'))
    audit=json.loads((runs/'pr3-pod2-e192-fingerprint-audit-20261214/1/execution/e192-fingerprint-audit.json').read_text(encoding='utf-8'))
    assert audit['status']=='PASS' and audit['cross_backend_hashes_equal'] and audit['mismatch_records']==0 and not audit['original_samples_modified']
    assert all(n['result.json']['cleanup_confirmed'] and n['record_schema']['records']==96 and n['record_schema']['missing_align_mode']==96 for n in evidence['nodes'])
    plan=json.loads((previous/'e192-full-plan.json').read_text(encoding='utf-8'))
    window=json.loads((previous/'window/full-window-summary.json').read_text(encoding='utf-8'))
    reference=json.loads((runs/'pr3-pod2-e192-full-window-20261213/3/execution/e192-full-window-summary.json').read_text(encoding='utf-8'))
    assert window['status']=='PASS' and (window['backend'],window['trial'],window['transport'])==('tilexr','B1','mte')
    assert window['control_dir']==evidence['active']['control'] and window['candidate']==CANDIDATE and window['worker_sha256']==FULL_SHA
    worker=json.loads((runs/READY_TASK/'corrected-assets/payload_full_e192.json').read_text(encoding='utf-8'))['worker']
    assert hashlib.sha256(worker.encode()).hexdigest()==FULL_SHA
    utility=Path(__file__).with_name('e192_full_records.py').read_text(encoding='utf-8')
    operation=utility+'''
root=Path(WINDOW['control_dir']);paths=sorted(root.glob('node*/*/rank*_benchmark.json'))
before={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths}
records,digest=load_window_records(WINDOW,BATCHES,WORKER_SOURCE)
assert digest==EXPECTED_DIGEST and len(records)==384
after={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in paths};assert before==after
print(json.dumps(dict(status='PASS',records_verified=len(records),output_hashes_sha256=digest,cleanup_confirmed=True,
 original_samples_modified=False,missing_align_mode_records=sum('align_mode' not in r for r in records.values()),
 alignment_evidence='pinned worker SHA + literal at-first argument + per-record clock + common rank reference',npu_workloads_started=False)),flush=True)
'''
    sys.path.insert(0,str(runs/'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64'))
    from direct_ssh import DirectSSH
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    values=dict(WINDOW=window,BATCHES=BATCHES,WORKER_SOURCE=worker,EXPECTED_DIGEST=reference['output_hashes_sha256'])
    with DirectSSH(output/'read-only-logs',HELPER) as ssh:
        checked=ssh.run('7.248.102.65',remote_script(operation,''.join(k+'='+repr(v)+'\n' for k,v in values.items())),'reverify-b1',timeout=120)
    assert checked.get('status')=='PASS' and checked['records_verified']==384,checked
    report=dict(window);report.update(plan,cleanup_confirmed=True,npu_workloads_started=True,
        output_hashes_sha256=checked['output_hashes_sha256'],output_records_verified=384,host_model_assertions_all_ranks=True,
        reference_a1_match=True,paired_performance_eligible=False,formal_abba_completed=False,
        source_iteration=4,original_execution_status='FAIL',original_failure_preserved=True,verification_npu_workloads_started=False,
        original_samples_modified=False,alignment_evidence=checked['alignment_evidence'],
        verification_kind='独立只读复验已完成B1；固定worker记录契约证明，不补字段、不重跑',
        scope='仅B1本窗12项；ABBA须四窗通过并从原始样本合并每侧60轮')
    (output/'e192-full-window-summary.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(dict(status='PASS',purpose='independent read-only B1 saved-window revalidation; original EXEC FAIL preserved',
        npu_workloads_started=False,original_samples_modified=False,recovered_window=report)),flush=True)


if __name__=='__main__':main()
