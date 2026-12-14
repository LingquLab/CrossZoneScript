"""在 .79 构建固定提交的完整算子，检查占用后运行一次 BS512。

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
source /usr/local/Ascend/cann-9.3.0/set_env.sh
export LD_LIBRARY_PATH="$root/dispatch-build:$root/runtime-install/lib:$root/runtime-install/lib64:$LD_LIBRARY_PATH"
export TILEXR_UDMA_ROOTINFO_PATH=/root/ubx-ep16-urma-79-topology/same_zone_across_4p-rootinfo.json
fixture=/root/ubx-ep16-urma-79ba0048a265/fixtures/ep16/bs512/expert_ids.bin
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
import json,subprocess
for kind in ('ctx','qp'):
    result=subprocess.run(['rdma','-j','resource','show',kind],capture_output=True,text=True,timeout=15)
    assert result.returncode==0,'NIC occupancy unknown: '+kind
    assert not [row for row in json.loads(result.stdout) if int(row.get('pid',0))>0
        and str(row.get('ifname',row.get('dev','hrn5_'))).startswith('hrn5_')], 'NIC occupied: '+kind
NIC
barrier=()
if [ "$urma_only" = 0 ]; then
 test -r "$root/dispatch-build/ubx_dispatch_round_barrier.o"
 barrier=(--barrier-kernel "$root/dispatch-build/ubx_dispatch_round_barrier.o")
fi
python3 "$root/source/dispatch/dispatch-release/tests/hardware/run_operator_full.py" \
 --worker "$root/dispatch-build/ubx_operator_full_test" \
 --kernel "$root/dispatch-build/ubx_operator_head.o" --fixture "$fixture" \
 --output "$root/operator-full-$trial" --timeout 1800 "${barrier[@]}" \
 > "$root/operator-full-$trial-run.log" 2>&1
'''


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True)
    args = json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    host, revision, trial = (args[key] for key in ('host', 'revision', 'trial'))
    assert host == 'root@90.90.93.79'
    assert re.fullmatch('[0-9a-f]{40}', revision) and re.fullmatch('trial[0-9]+', trial)
    urma_only = args['urma_only']
    assert isinstance(urma_only, bool) and not args.get('reboot_before_test', False)
    directory = Path(args['directory'])
    folder = Path(__file__).resolve().parent
    prefix = 'server79-'+('urma-only-' if urma_only else 'full-mixed-')+revision[:12]+'-'+trial
    receipt = Path(prefix+'.green.json')
    assert not receipt.exists() and not directory.exists(), 'saved state exists; inspect without replay'
    state = dict(host=host, revision=revision, trial=trial, reboot=False, workload_launched=False,
                 phase='build', validation_passed=False, urma_only=urma_only)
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
            state['phase'] = 'occupancy'
            inventory = dict(version=1, defaults=dict(user='root', devices=list(range(16)),
                             probe_timeout_seconds=30), environments=[dict(name='server79', host='90.90.93.79')])
            env_file = Path(prefix+'-env-list.json')
            env_file.write_text(json.dumps(inventory), encoding='utf-8')
            checked = subprocess.run([sys.executable, str(folder/'npu_status_check.py'), str(env_file),
                '--wait-timeout', '120', '--interval', '5'], capture_output=True, timeout=150)
            Path(prefix+'-idle.green.json').write_bytes(checked.stdout)
            assert checked.returncode == 0 and json.loads(checked.stdout)['safe_to_use'], 'NPU busy or unknown'
            state['npu_idle'] = True
            state['phase'] = 'test'
            receipt.write_text(json.dumps(state), encoding='utf-8')
            state['workload_launched'] = None  # SSH interruption cannot prove whether launch occurred.
            result = remote(host, ['bash','-s','--',root,trial,revision,str(int(urma_only))], RUN.encode(), timeout=2100)
            Path(prefix+'-remote.green.log').write_bytes(result.stdout+result.stderr)
            state['remote_exit'] = result.returncode
            query = remote(host, ['python3','-',root,trial], namespace['QUERY'].encode(), timeout=120)
            Path(prefix+'-saved.green.log').write_bytes(query.stdout+query.stderr)
            assert query.returncode == 0, 'saved evidence read failed'
            saved = json.loads(query.stdout)
            Path(prefix+'-run.green.json').write_text(json.dumps(saved), encoding='utf-8')
            state['run'] = {k:v for k,v in saved.items() if k not in ('round_records','trace_records')}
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
            if saved['trace_count']:
                state['phase'] = 'trace'
                invoke(folder/'operator_full_trace_download.py', args, prefix+'-download.args.json')
                invoke(folder/'operator_full_trace_convert.py', args, prefix+'-convert.args.json')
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
