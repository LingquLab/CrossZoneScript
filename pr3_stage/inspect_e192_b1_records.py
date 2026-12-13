"""只读恢复B1已保存窗口、cleanup和记录字段证据；不重跑、不修改样本。"""
import argparse
import ast
import concurrent.futures
import hashlib
import json
from pathlib import Path
import re
import sys

from inspect_failed_window import compact_node
from run_e192_full_window import BATCHES,CANDIDATE,CURRENT_WHEEL,FULL_SHA,READY_TASK
from run_queued64_full import BASE_SHA


SCHEMA='''
    rows=[read_json(p) for p in sorted((root/'samples').glob('*-t*/rank*_benchmark.json'))]
    r['record_schema']=dict(records=len(rows),top_level_key_sets=sorted({tuple(sorted(x)) for x in rows}),
        missing_align_mode=sum('align_mode' not in x for x in rows),
        align_modes=sorted({str(x.get('align_mode','MISSING')) for x in rows}),
        measurement_key_sets=sorted({tuple(sorted(x.get('measurement',{}))) for x in rows}),
        measurement_align_modes=sorted({str(x.get('measurement',{}).get('align_mode','MISSING')) for x in rows}),
        clock_align_values=sorted({str(x.get('clock_align','MISSING')) for x in rows}),
        clock_alignment_lengths=sorted({len(x.get('clock_alignment',[])) for x in rows}),
        clock_alignment_key_sets=sorted({tuple(sorted(a)) for x in rows for a in x.get('clock_alignment',[])}),
        output_hash_present=sum(isinstance(x.get('output_sha256'),str) and bool(re.fullmatch('[0-9a-f]{64}',x['output_sha256'])) for x in rows),
        validation_controls=sorted({str(x.get('validation_control','MISSING')) for x in rows}),
        sample_counts=sorted({len(x.get('measurement',{}).get('samples',[])) for x in rows}))
'''


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--args-file',type=Path,required=True,help='显式空JSON；仅full-window/4 TileXR B1和已通过/3 Native A1的落盘结果、固定65–68当前占用/目标进程及字段schema；不执行算子、不修改样本、不清理进程。')
    args=p.parse_args();assert json.loads(args.args_file.read_text(encoding='utf-8'))=={}
    output=args.args_file.resolve().parent;runs=Path.cwd()/'runs'
    execution=runs/'pr3-pod2-e192-full-window-20261213/4/execution';phase=execution/'window'
    active=json.loads((phase/'active-window.json').read_text(encoding='utf-8'))
    hosts=['7.248.102.'+str(i) for i in range(65,69)]
    assert active['hosts']==hosts and active['candidate']==CANDIDATE and active['wheel_sha256']==CURRENT_WHEEL
    assert (active['backend'],active['transport'],active['trial'])==('tilexr','mte','B1')
    assert active['worker_sha256']==FULL_SHA and active['num_experts']==192 and active['timer_order']==[0,1]
    assert [x['tokens'] for x in active['plan']]==BATCHES
    assert re.fullmatch('ep32-e192-perf-full-mte-B1-[0-9a-f]{10}',active['run_id'])
    window=json.loads((phase/'full-window-summary.json').read_text(encoding='utf-8'))
    assert window['control_dir']==active['control'] and window['candidate']==CANDIDATE
    wrapper=json.loads((execution/'e192-full-state.json').read_text(encoding='utf-8'))
    source=(runs/'pr3-pod2-full-mte-native-A1-20261212/1/execution/script.py').read_text(encoding='utf-8')
    assert hashlib.sha256(source.encode()).hexdigest()==BASE_SHA
    payload=next(ast.literal_eval(n.value) for n in ast.parse(source).body if isinstance(n,ast.Assign) and any(isinstance(t,ast.Name) and t.id=='PAYLOAD' for t in n.targets))
    prepared=json.loads((runs/READY_TASK/'corrected-assets/payload_full_e192.json').read_text(encoding='utf-8'))
    worker=prepared['worker'];assert hashlib.sha256(worker.encode()).hexdigest()==FULL_SHA
    snippets=[dict(line=i+1,text=line.strip()[:500]) for i,line in enumerate(worker.splitlines())
        if 'align_mode' in line or 'record=records[0]' in line or "record['output_sha256']" in line]
    remote=Path(__file__).with_name('inspect_failed_window_remote.py').read_text(encoding='utf-8')
    marker='    print(json.dumps(r), flush=True)';assert remote.count(marker)==1
    remote=remote.replace(marker,SCHEMA+'\n'+marker);compile(remote,'b1-schema-read-only','exec')
    sys.path.insert(0,str(runs/'pr3-verified32-standalone-image-backup-20261212/1/execution/source/deepgemm_green64'))
    from direct_ssh import DirectSSH
    from session_ssh import HELPER
    from deploy_four_direct import remote_script
    with DirectSSH(output/'read-only-logs',HELPER) as ssh:
        def query(item):
            node,host=item;fields=dict(RUN_ID=active['run_id'],HOST=host,NODE=node,TARGET_MASTER=hosts[0],RESOURCE_CODE=payload['resource'])
            return ssh.run(host,remote_script(remote,''.join(k+'='+repr(v)+'\n' for k,v in fields.items())),'b1-evidence-'+str(node),timeout=90)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:nodes=list(pool.map(query,enumerate(hosts)))
    assert all(n.get('status')=='queried' for n in nodes),'read-only query unavailable; no workload rerun'
    report=dict(status='PASS',purpose='read-only evidence for B1 record-verifier failure; not workload PASS',
        npu_workloads_started=False,original_samples_modified=False,wrapper_state=wrapper,
        active={k:active[k] for k in ('run_id','control','backend','transport','trial','candidate','worker_sha256','num_experts','timer_order')},
        saved_controller_window=window,worker_schema_source=snippets,
        native_a1_reference=json.loads((runs/'pr3-pod2-e192-full-window-20261213/3/execution/e192-full-window-summary.json').read_text(encoding='utf-8')),
        nodes=nodes)
    (output/'e192-b1-record-evidence.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    exported=dict(report);exported.pop('native_a1_reference')
    exported['native_a1_output_hashes_sha256']=report['native_a1_reference']['output_hashes_sha256']
    exported['nodes']=[dict(compact_node(n),record_schema=n.get('record_schema')) for n in nodes]
    assert len(json.dumps(exported).encode())<55000,'saved evidence too large; do not rerun workload'
    print(json.dumps(exported),flush=True)


if __name__=='__main__':main()
