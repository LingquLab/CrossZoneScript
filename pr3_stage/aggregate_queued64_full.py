"""64p四个已通过窗口合并ABBA；只读原始采样并写本实验汇总，不启动NPU。"""
import argparse
import ast
import hashlib
import json
from pathlib import Path
import sys

from run_queued64_full import BASE_SHA,SOURCE_SHA,CANDIDATE,WORKER_SHA,literal_assignments

AGGREGATE_SHA='08201e9e763ecb7d934409deed54560b6c96493bf80efc943d9b653fc6b13431'
ORDER=[('native','A1'),('tilexr','B1'),('tilexr','B2'),('native','A2')]


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path,required=True,help='显式JSON：window_iterations默认[1,2,3,4]，必须是本会话已通过同profile的A1/B1/B2/A2四窗；原始采样不修改，不启动NPU')
    args=parser.parse_args();config=json.loads(args.args_file.read_text(encoding='utf-8'))
    iterations=config.get('window_iterations',[1,2,3,4])
    assert len(iterations)==4 and len(set(iterations))==4 and all(type(i) is int and i>0 for i in iterations)
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs';windows=[];first=None
    for iteration,(backend,trial) in zip(iterations,ORDER):
        row=json.loads((runs/f'pr3-green64-resumed-full-20261213/{iteration}/execution/queued64-full-summary.json').read_text(encoding='utf-8'))
        assert row['status']=='PASS' and row['world_size']==64 and row['all_nodes_cleanup_confirmed']
        assert row['backend']==backend and row['trial']==trial and row['transport'] in ('urma6','urma6p2')
        assert row['candidate']==CANDIDATE and row['worker_sha256']==WORKER_SHA and len(row['cases'])==12
        if first is None:first=row
        assert row['transport']==first['transport'] and row['output_hashes_sha256']==first['output_hashes_sha256']
        windows.append({k:row[k] for k in ('trial','backend','transport','candidate','worker_sha256','control_dir')})
    source=(runs/'pr3-green64-full-main-matrix-20261213/3/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(source.encode()).hexdigest()==SOURCE_SHA
    code=literal_assignments(source)['AGGREGATE_CODE'];assert hashlib.sha256(code.encode()).hexdigest()==AGGREGATE_SHA
    base=(runs/'pr3-pod2-full-mte-native-A1-20261212/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(base.encode()).hexdigest()==BASE_SHA
    payload=next(ast.literal_eval(n.value) for n in ast.parse(base).body if isinstance(n,ast.Assign)
        and any(isinstance(t,ast.Name) and t.id=='PAYLOAD' for t in n.targets))
    snapshot=runs/'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64';sys.path.insert(0,str(snapshot))
    from direct_ssh import DirectSSH
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    prelude='WINDOWS='+repr(windows)+'\nMEASURE_CODE='+repr(payload['measure'])+'\n'
    with DirectSSH(output/'aggregate-logs',HELPER) as ssh:
        report=ssh.run('7.248.102.57',remote_script(code,prelude),'aggregate-validated64-abba',timeout=180)
    assert report.get('status')=='PASS' and report['world_size']==64 and len(report['cases'])==12,report
    assert report['output_sha256_match'] and report['all_windows_cleanup_confirmed'] and report['iterations_per_side']==60
    configuration=dict(first['configuration'])
    configuration.update(statistics='同轮64rank最大NPU stream event耗时的Min/P50/P95/Max，us；每窗口10预热+30正式，ABBA合并每侧60正式',
        warmups_per_window=10,iterations_per_window=30,iterations_per_side=60)
    report.update(configuration=configuration,formal_abba_completed=True,source_iterations=iterations,
        npu_workloads_started=False,original_samples_modified=False,prior_failed_mte_window_preserved=True)
    (output/'queued64-abba-summary.json').write_bytes((json.dumps(report,ensure_ascii=False,indent=2)+'\n').encode('utf-8'))
    exported={k:v for k,v in report.items() if k!='cases'};exported['cases']=[]
    for row in report['cases']:
        case={k:row[k] for k in ('bs','timer','clock','tilexr_vs_native_percent')}
        for side in ('native','tilexr'):
            case[side]={k:row[side][k] for k in ('slowest_rank_us','rank_range_us','all_rank_duration_us')}
        exported['cases'].append(case)
    print(json.dumps(exported),flush=True)


if __name__=='__main__':main()
