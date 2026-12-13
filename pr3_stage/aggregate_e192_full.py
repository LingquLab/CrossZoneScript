"""只读合并已通过的E192 full四窗原始采样；不启动NPU。"""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import sys

from run_e192_full_window import BATCHES,FULL_SHA,ORDER,READY_TASK
from run_queued64_full import BASE_SHA,CANDIDATE


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--args-file',type=Path,required=True,help='显式JSON：window_iterations必填，四个同profile的Native A1/TileXR B1/B2/Native A2已验收窗口；b1_recovery_iteration默认null，显式指定时从独立只读B1复验任务取摘要，保留原FAIL。读取原始30+30采样合并每侧60轮，重验E192身份/输出/cleanup；不改原样本、不启动NPU。')
    args=p.parse_args();config=json.loads(args.args_file.read_text(encoding='utf-8'))
    assert set(config)<= {'window_iterations','b1_recovery_iteration'} and 'window_iterations' in config
    recovered=config.get('b1_recovery_iteration')
    assert recovered is None or (type(recovered) is int and recovered>0)
    iterations=config['window_iterations'];assert type(iterations) is list and len(iterations)==len(set(iterations))==4
    assert all(type(i) is int and i>0 for i in iterations)
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs';windows=[]
    for iteration,(backend,trial) in zip(iterations,ORDER):
        path=runs/f'pr3-pod2-e192-full-window-20261213/{iteration}/execution/e192-full-window-summary.json'
        if trial=='B1' and recovered is not None:
            path=runs/f'pr3-pod2-e192-b1-record-reverify-20261214/{recovered}/execution/e192-full-window-summary.json'
        row=json.loads(path.read_text(encoding='utf-8'))
        if trial=='B1' and recovered is not None:
            assert row['source_iteration']==iteration and row['original_failure_preserved'] is True and row['verification_npu_workloads_started'] is False
        assert row['status']=='PASS' and row['num_experts']==192 and row['cleanup_confirmed']
        assert row['backend']==backend and row['trial']==trial and row['worker_sha256']==FULL_SHA
        if windows:
            assert row['transport']==windows[0]['transport'] and row['output_hashes_sha256']==windows[0]['output_hashes_sha256']
        windows.append(row)
    base=(runs/'pr3-pod2-full-mte-native-A1-20261212/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(base.encode()).hexdigest()==BASE_SHA
    payload=next(ast.literal_eval(n.value) for n in ast.parse(base).body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='PAYLOAD' for t in n.targets))
    utility=Path(__file__).with_name('e192_full_records.py').read_text(encoding='utf-8')
    worker=json.loads((runs/READY_TASK/'corrected-assets/payload_full_e192.json').read_text(encoding='utf-8'))['worker']
    assert hashlib.sha256(worker.encode()).hexdigest()==FULL_SHA
    operation=utility+'''
import types
measure=types.ModuleType('measure');exec(compile(MEASURE_CODE,'verified-measure','exec'),measure.__dict__)
loaded=[];digests=[]
for window in WINDOWS:
 records,digest=load_window_records(window,BATCHES,WORKER_SOURCE);loaded.append(records);digests.append(digest)
assert len(set(digests))==1
cases=[]
for bs in BATCHES:
 for timer in (0,1):
  native=summarize_merged_rank_samples(measure,loaded[0],loaded[3],bs,timer)
  tilexr=summarize_merged_rank_samples(measure,loaded[1],loaded[2],bs,timer)
  assert native['slowest_rank_us']['count']==tilexr['slowest_rank_us']['count']==60
  cases.append(dict(bs=bs,timer=timer,clock=1,native=native,tilexr=tilexr,
   tilexr_vs_native_percent=(tilexr['slowest_rank_us']['p50']/native['slowest_rank_us']['p50']-1)*100))
print(json.dumps(dict(status='PASS',world_size=32,num_experts=192,cases=cases,output_hashes_sha256=digests[0],
 cleanup_confirmed=True,original_samples_modified=False,npu_workloads_started=False,iterations_per_side=60,
 sampler_sha256=hashlib.sha256(MEASURE_CODE.encode()).hexdigest())),flush=True)
'''
    sys.path.insert(0,str(runs/'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64'))
    from direct_ssh import DirectSSH
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    fields=[{k:w[k] for k in ('control_dir','backend','trial','transport')} for w in windows]
    prelude='WINDOWS='+repr(fields)+'\nBATCHES='+repr(BATCHES)+'\nMEASURE_CODE='+repr(payload['measure'])+'\nWORKER_SOURCE='+repr(worker)+'\n'
    with DirectSSH(output/'aggregate-logs',HELPER) as ssh:
        report=ssh.run('7.248.102.65',remote_script(operation,prelude),'aggregate-e192-full',timeout=180)
    assert report.get('status')=='PASS' and report['num_experts']==192 and len(report['cases'])==12,report
    assert report['iterations_per_side']==60 and report['cleanup_confirmed'] and not report['npu_workloads_started']
    report.update(formal_abba_completed=True,transport=windows[0]['transport'],batches=BATCHES,
        worker_sha256=FULL_SHA,candidate=CANDIDATE,source_iterations=iterations,
        b1_recovery_iteration=recovered,
        reference_policy='四窗均E192，逐rank输出指纹一致；每侧两窗原始采样合并60轮，不平均分位数',
        statistics='同轮32rank最大NPU stream event的Min/P50/P95/Max，单位µs；C1/at-first，phase关闭')
    (output/'e192-full-abba-summary.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(json.dumps(report),flush=True)


if __name__=='__main__':main()
