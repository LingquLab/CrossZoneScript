"""在指定UBX服务器构建固定提交的完整算子，检查占用后运行一次BS512。

源码与依赖由绿区拉取并上传；不重启、不重试已有 trial。完整证据留在任务目录，
成功或失败都保留实际状态；可用的 trace 下载校验后仅保留一个 .trace 文件。
"""
import argparse
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys

RUN = r'''set -eo pipefail
root=$1
trial=$2
revision=$3
urma_only=$4
clock_sync=$5
cann_env=$6
rootinfo=$7
fixture=$8
explicit_nics=$9
nic_names=${10}
trace_first=${11}
source "$cann_env"
unset ASCEND_VISIBLE_DEVICES ASCEND_RT_VISIBLE_DEVICES
export LD_LIBRARY_PATH="$root/dispatch-build:$root/runtime-install/lib:$root/runtime-install/lib64:$LD_LIBRARY_PATH"
export TILEXR_UDMA_ROOTINFO_PATH="$rootinfo"
test "$(cat "$root/build-revision")" = "$revision"
test "$(cat "$root/build-status.txt")" = 'complete 0'
test -r "$TILEXR_UDMA_ROOTINFO_PATH"
test -r "$fixture"
test ! -e "$root/operator-full-$trial"
python3 - "$root/dispatch-build/ubx_operator_full_test" "$urma_only" <<'CHECK'
import subprocess,sys
symbols=subprocess.run(['nm','-C',sys.argv[1]],capture_output=True,text=True,check=True).stdout
has_provider='MakeEp16RdmaProvider' in symbols
assert has_provider == (sys.argv[2] == '0'), 'worker transport does not match requested configuration'
CHECK
python3 - <<'NIC'
import json,pathlib,subprocess
nics={path.name for path in pathlib.Path('/sys/class/infiniband').iterdir()}
for kind in ('ctx','qp'):
    result=subprocess.run(['rdma','-j','resource','show',kind],capture_output=True,text=True,timeout=15)
    assert result.returncode==0,'NIC occupancy unknown: '+kind
    owners=[]
    def collect(value,inherited=None):
        if isinstance(value,list):
            for row in value:collect(row,inherited)
        elif isinstance(value,dict):
            device=str(value.get('ifname',value.get('dev',inherited))).split('/')[0]
            if device in nics and int(value.get('pid',0))>0:owners.append(value['pid'])
            for child in value.values():
                if isinstance(child,(dict,list)):collect(child,device)
    collect(json.loads(result.stdout))
    assert not owners,'NIC occupied: '+kind
NIC
barrier=()
if [ "$urma_only" = 0 ]; then
 test -r "$root/dispatch-build/ubx_dispatch_round_barrier.o"
 barrier=(--barrier-kernel "$root/dispatch-build/ubx_dispatch_round_barrier.o")
fi
clock=()
if [ "$clock_sync" = 1 ]; then
 clock=(--clock-models "$root/operator-full-$trial-calibration/clock-calibration" --clock-kernel "$root/clock-build/ubx_clock_wait.o")
fi
nic_args=()
if [ "$explicit_nics" = 1 ]; then
 read -r -a nics <<< "$nic_names"
 test "${#nics[@]}" = 16
 nic_args=(--nics "${nics[@]}")
fi
trace_args=()
if [ "$trace_first" = 1 ]; then trace_args=(--trace-first-round); fi
python3 "$root/source/dispatch/dispatch-release/tests/hardware/run_operator_full.py" \
 --worker "$root/dispatch-build/ubx_operator_full_test" \
 --kernel "$root/dispatch-build/ubx_operator_head.o" --fixture "$fixture" \
 --output "$root/operator-full-$trial" --timeout 1800 "${barrier[@]}" "${clock[@]}" "${nic_args[@]}" "${trace_args[@]}" \
 > "$root/operator-full-$trial-run.log" 2>&1
'''

CLOCK_METADATA = r'''
models={};targets=[];round_records={}
for rank in range(16):
    path=folder/'groups4-bs512'/f'rank{rank}.jsonl'
    if not path.is_file() or not path.stat().st_size:continue
    row=json.loads(path.read_text().splitlines()[-1])
    if row.get('rank_end'):
        round_records[str(rank)]={key:row[key] for key in ('round','rank_begin','rank_end','barrier','cores')}
    if row.get('clock_aligned'):
        models[str(rank)]=row['clock_model'];targets.append(row['clock_target'])
out['clock_metadata']={}
if len(models)==16 and len(set(targets))==1:
    out['clock_metadata']=dict(clock_models=models,clock_target=targets[0],round_records=round_records)
assert not out['trace_count'] or (len(models)==16 and len(set(targets))==1),'trace clock metadata incomplete or targets differ'
print(json.dumps(out,separators=(',',':')))
'''


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    host, revision, trial = (args[key] for key in ('host', 'revision', 'trial'))
    assert host in ('root@90.90.93.79','root@90.90.93.188')
    suffix=host.rsplit('.',1)[1]
    folder = Path(__file__).resolve().parent
    sites=json.loads((folder/'operator_full_sites.json').read_text(encoding='utf-8'))
    args=dict(sites[host],**args)
    assert re.fullmatch('[0-9a-f]{40}', revision) and re.fullmatch('trial[0-9]+', trial)
    urma_only = args['urma_only']
    assert isinstance(urma_only, bool) and not args.get('reboot_before_test', False)
    clock_sync = args.get('clock_sync', False)
    assert isinstance(clock_sync, bool) and not (clock_sync and urma_only)
    trace_first = args.get('trace_first_round', False)
    assert isinstance(trace_first, bool)
    directory = Path(args['directory'])
    prefix = 'server'+suffix+'-'+('urma-only-' if urma_only else 'full-mixed-')+revision[:12]+'-'+trial
    receipt = Path(prefix+'.green.json')
    assert not receipt.exists() and not directory.exists(), 'saved state exists; inspect without replay'
    state = dict(host=host, revision=revision, trial=trial, reboot=False, workload_launched=False,
                 phase='build', validation_passed=False, urma_only=urma_only, clock_sync=clock_sync,
                 trace_first_round=trace_first)
    receipt.write_text(json.dumps(state), encoding='utf-8')
    namespace = runpy.run_path(str(folder/'operator_full_run.py'))
    remote = namespace['remote']
    invoke = runpy.run_path(str(folder/'operator_full_build_measure.py'))['invoke']
    capture = io.StringIO()
    root = '/root/ubx-ep16-urma-'+revision[:12]
    code = 10
    try:
        with redirect_stdout(capture):
            stage = dict(args, operator_only=False, operator_test=True, qualification='',
                         tail_diagnostics=False, sq_diagnostics=False)
            invoke(folder/'shared24/observer_stage.py', stage, prefix+'-stage.args.json')
            state['built'] = True
            state['phase'] = 'prerequisites'
            prepared=remote(host,['python3','-',root,trial,json.dumps(args)],
                (folder/'operator_test_preflight.py').read_bytes(),timeout=60)
            Path(prefix+'-prerequisites.green.log').write_bytes(prepared.stdout+prepared.stderr)
            assert prepared.returncode==0,'test prerequisites unavailable'
            state['preflight']=json.loads(prepared.stdout)
            nics=state['preflight']['nics']
            if clock_sync:
                state['phase'] = 'clock-build'
                manifest=(folder/args.get('source_manifest','operator_bac66bb_sources.json')).read_text(encoding='utf-8')
                built = remote(host, ['bash','-s','--',root,args['cann_env'],args['clock_source'],args['clock_install'],manifest],
                    (folder/'operator_clock_build.sh').read_bytes().replace(b'\r\n',b'\n'), timeout=900)
                Path(prefix+'-clock-build.green.log').write_bytes(built.stdout+built.stderr)
                assert built.returncode == 0, 'clock tools build or baseline identity check failed'
                state['clock_build'] = json.loads(built.stdout)
            state['phase'] = 'occupancy'
            inventory = dict(version=1, defaults=dict(user='root', devices=list(range(16)),
                             probe_timeout_seconds=30), environments=[dict(name='server'+suffix, host=host.split('@')[1])])
            env_file = Path(prefix+'-env-list.json')
            env_file.write_text(json.dumps(inventory), encoding='utf-8')
            checked = subprocess.run([sys.executable, str(folder/'npu_status_check.py'), str(env_file),
                '--wait-timeout', '120', '--interval', '5'], capture_output=True, timeout=150)
            Path(prefix+'-idle.green.json').write_bytes(checked.stdout)
            assert checked.returncode == 0 and json.loads(checked.stdout)['safe_to_use'], 'NPU busy or unknown'
            state['npu_idle'] = True
            if clock_sync:
                state['phase'] = 'clock-calibration'
                receipt.write_text(json.dumps(state), encoding='utf-8')
                calibrated = remote(host, ['bash','-c',
                    'source "$1" >&2 && shift && exec python3 - "$@"',
                    'clock-calibration',args['cann_env'],root,trial,args['clock_install'],json.dumps(nics)],
                    (folder/'operator_clock_calibrate.py').read_bytes(), timeout=250)
                Path(prefix+'-calibration.green.log').write_bytes(calibrated.stdout+calibrated.stderr)
                assert calibrated.returncode == 0, 'clock calibration failed'
                state['clock_calibration'] = json.loads(calibrated.stdout)
                checked = subprocess.run([sys.executable, str(folder/'npu_status_check.py'), str(env_file),
                    '--wait-timeout', '120', '--interval', '5'], capture_output=True, timeout=150)
                Path(prefix+'-post-calibration-idle.green.json').write_bytes(checked.stdout)
                assert checked.returncode == 0 and json.loads(checked.stdout)['safe_to_use'], 'NPU busy or unknown after calibration'
            state['phase'] = 'test'
            receipt.write_text(json.dumps(state), encoding='utf-8')
            state['workload_launched'] = None  # SSH interruption cannot prove whether launch occurred.
            command=['bash','-s','--',root,trial,revision,str(int(urma_only)),str(int(clock_sync)),
                args['cann_env'],args['rootinfo'],args['fixture'],str(int(args['explicit_nics'])),' '.join(nics),str(int(trace_first))]
            result = remote(host, command, RUN.encode(), timeout=2100)
            Path(prefix+'-remote.green.log').write_bytes(result.stdout+result.stderr)
            state['remote_exit'] = result.returncode
            query_script = namespace['QUERY']
            if clock_sync:
                query_script = query_script.replace("print(json.dumps(out,separators=(',',':')))", CLOCK_METADATA)
            query = remote(host, ['python3','-',root,trial], query_script.encode(), timeout=120)
            Path(prefix+'-saved.green.log').write_bytes(query.stdout+query.stderr)
            assert query.returncode == 0, 'saved evidence read failed'
            saved = json.loads(query.stdout)
            Path(prefix+'-run.green.json').write_text(json.dumps(saved), encoding='utf-8')
            state['run'] = {k:v for k,v in saved.items() if k not in ('round_records','trace_records','clock_metadata')}
            state['workload_launched'] = bool(saved['round_records'] or saved['logs'])
            state['round_record_counts'] = sorted(set(saved['round_records'].values()))
            summary = saved['summary'] or {}
            state['validation_passed'] = (result.returncode == 0 and summary.get('status') == 'PASS'
                and summary.get('backend') == ('URMA+MEM' if urma_only else 'URMA+RDMA NDA+MEM')
                and summary.get('aiv_cores') == (40 if urma_only else 56)
                and summary.get('sender_cores') == (16 if urma_only else 32)
                and summary.get('rdma_qps_per_rank') == (0 if urma_only else 32)
                and summary.get('measured_rounds') == 50 and state['round_record_counts'] == [61]
                and len(saved['round_records']) == 32 and saved['trace_count'] == 16)
            if clock_sync:
                alignment = summary.get('clock_alignment', {})
                state['clock_alignment'] = alignment
                state['metrics'] = {key:value for key,value in summary.get('aggregate', {}).items()
                    if key in ('rank_elapsed_us','acl_elapsed_us','core_elapsed_mean_us','local_sync_wait_mean_us','round_barrier_us','head_last_doorbell_us',
                               'urma_doorbell_to_cq_us','rdma_doorbell_to_cq_us','receiver_output_complete_us')}
                if args.get('require_local_sync'):
                    state['device_timing_statistics']=summary.get('device_timing_statistics',{})
                    state['validation_passed'] &= (summary.get('full_abi')==3
                        and summary.get('primary_metric')=='rank_elapsed_us'
                        and state['device_timing_statistics'].get('rank_samples',{}).get('samples')==800
                        and state['device_timing_statistics'].get('slowest_rank_per_round',{}).get('samples')==50
                        and state['device_timing_statistics'].get('core_samples',{}).get('samples')==44800
                        and len(saved['clock_metadata'].get('round_records',{}))==16)
                state['validation_passed'] &= (alignment.get('enabled') is True
                    and alignment.get('shared_targets_verified') == 61 and alignment.get('missed_targets') == 0)
            if saved['trace_count']:
                state['phase'] = 'trace'
                invoke(folder/'operator_full_trace_download.py', args, prefix+'-download.args.json')
                convert_args = dict(args)
                if clock_sync:
                    convert_args.update(saved['clock_metadata'])
                invoke(folder/'operator_full_trace_convert.py', convert_args, prefix+'-convert.args.json')
                finalize = runpy.run_path(str(folder/'operator_full_server79.py'))['finalize']
                state['trace'] = finalize(directory, host, revision, trial, remote)
            code = 0 if state['validation_passed'] else 10
            state['phase'] = 'complete' if code == 0 else 'failed'
    except (Exception, SystemExit) as error:
        state.update(failed_phase=state['phase'], phase='failed', error_type=type(error).__name__)
    finally:
        Path(prefix+'.green.log').write_text(capture.getvalue(), encoding='utf-8')
        state['exit_code'] = code
        receipt.write_text(json.dumps(state), encoding='utf-8')
    output = dict(state)
    if len(json.dumps(output).encode()) > 10500:
        output.pop('run', None)
        output['full_summary_saved_locally'] = True
    value = json.dumps(output, separators=(',',':'))
    assert len(value.encode()) < 11000
    print(value)
    return code


if __name__ == '__main__':
    raise SystemExit(main())
