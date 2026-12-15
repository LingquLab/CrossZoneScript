"""Run one fixed full-operator BS512 experiment and collect bounded saved evidence.

Builds and artifacts belong to a commit-specific directory. No reset, reboot,
fallback to operator_head, or retry of an existing experiment is performed.
"""
import argparse
import json
import os
from pathlib import Path
import re
import runpy
import shlex
import shutil
import subprocess
import sys

OPTIONS = ['-o', 'BatchMode=yes', '-o', 'ConnectTimeout=12', '-o', 'StrictHostKeyChecking=yes']


def ssh_tool():
    windows = Path(os.environ.get('WINDIR', 'C:/Windows'))/'System32/OpenSSH/ssh.exe'
    return str(windows) if windows.exists() else shutil.which('ssh')


def remote(host, command, payload=None, timeout=120):
    return subprocess.run([ssh_tool(), *OPTIONS, host, shlex.join(command)],
                          input=payload, capture_output=True, timeout=timeout)


def check_idle(folder,args,env_file,label):
    if args.get('allow_unknown_npu_query',False):
        assert args['host']=='root@90.90.93.79' and args['clear_occupants']
        Path(label+'.green.json').write_text(json.dumps({'npu_status':'unknown','user_authorized_direct_test':True}))
        return
    # 清理后仍可能有新任务进入；仅对已确认busy执行用户授权清理，unknown立即停止。
    attempts=4 if args.get('clear_occupants',False) else 1
    for attempt in range(1,attempts+1):
        command=[sys.executable,str(folder/'npu_status_check.py'),str(env_file)]
        if not args.get('clear_occupants',False):command+=['--wait-timeout','120','--interval','5']
        checked=subprocess.run(command,capture_output=True,timeout=150)
        Path(label+'.green.json').write_bytes(checked.stdout)
        Path(label+'-'+str(attempt)+'.green.log').write_bytes(checked.stdout+checked.stderr)
        data=json.loads(checked.stdout)
        if checked.returncode==0 and data['safe_to_use']:return
        assert checked.returncode==1 and data.get('status')=='busy' and data['summary']['unknown']==0, 'NPU occupancy indeterminate; no workload launched'
        if not args.get('clear_occupants',False) or attempt==attempts:break
        release_label='operator-full-'+args['revision'][:12]+'-'+args.get('trial','trial1')+'-'+label+'-'+str(attempt)+'-release'
        released=remote(args['host'],['python3','-I','-',release_label,'root-'+args['host'].rsplit('.',1)[1]],
            (folder/'shared24/release_devices79.py').read_bytes(),timeout=160)
        Path(release_label+'.green.log').write_bytes(released.stdout+released.stderr)
        assert released.returncode==0 and json.loads(released.stdout)['ready'], 'busy-gate resource cleanup failed; no workload launched'
    raise AssertionError('NPU remains busy after bounded cleanup; no workload launched')


SOURCE_QUERY = r'''import hashlib,json,pathlib,sys
root,baseline=(pathlib.Path(p) for p in sys.argv[1:3])
expected=set(json.loads(sys.argv[3]));changed=set();checked=0
assert expected <= {'host/operator_full.cpp','include/ubx/operator_full_launch.h','include/ubx/operator_full_receiver.h','include/ubx/operator_head_wqe.h','include/ubx/operator_head_plan.h','kernel/operator_head.cpp','include/ubx/operator_full.h','include/ubx/operator_full_sync.h','kernel/dispatch.cpp','include/ubx/ep16_receiver_control.h','include/ubx/operator_full_trace.h','include/ubx/operator_full_relay.h','include/ubx/ep16_flag_pipeline.h','include/ubx/receiver_engine.h'}
for directory in ('kernel','include','host'):
 left=baseline/'source/dispatch/dispatch-release'/directory
 right=root/'source/dispatch/dispatch-release'/directory
 before={str(p.relative_to(left)):hashlib.sha256(p.read_bytes()).hexdigest() for p in left.rglob('*') if p.is_file()}
 after={str(p.relative_to(right)):hashlib.sha256(p.read_bytes()).hexdigest() for p in right.rglob('*') if p.is_file()}
 assert before and after,'operator source unavailable: '+directory
 changed.update(directory+'/'+p for p in before.keys()|after.keys() if before.get(p)!=after.get(p))
 checked+=len(before)
assert changed==expected,'unexpected operator source changes: '+str(sorted(changed^expected))
(root/'operator-source-equivalence.json').write_text(json.dumps({'matches':not changed,
 'expected_changes_match':True,
 'kernel_sources_match':not any(p.startswith('kernel/') for p in changed),
 'kernel_and_device_headers_match':not any(p.startswith('kernel/') or (p.startswith('include/') and p!='include/ubx/operator_full_launch.h') for p in changed),
 'changed_paths':sorted(changed),'files':checked,'baseline':str(baseline)}))
'''


REMOTE = r'''set -eo pipefail
root=$1
operator_root=$2
trial=$3
cann_env=$4
rootinfo=$5
fixture=$6
expected_changes=$7
clock_aligned=$8
profile_mode=$9
bs=${10-512}
receiver_quiet_us=${11-0}
nics_json=${12-"[]"}
trace_all=${13:-false}
source "$cann_env"
export LD_LIBRARY_PATH="$root/dispatch-build:$root/runtime-install/lib:$root/runtime-install/lib64:$LD_LIBRARY_PATH"
export TILEXR_UDMA_ROOTINFO_PATH="$rootinfo"
test -r "$rootinfo"
test -r "$fixture"
test -x "$root/dispatch-build/ubx_operator_full_test"
test -r "$root/dispatch-build/ubx_operator_head.o"
test ! -e "$root/operator-full-$trial"
# Require the declared differences; all other operator files must match.
python3 - "$root" "$operator_root" "$expected_changes" <<'SOURCES'
''' + SOURCE_QUERY + r'''SOURCES
# NPU contexts and NIC resources can disappear at different times after calibration.
# Keep the NIC guard, but wait for observed resource holders to drain before launch.
python3 - "$root" "$trial" <<'NIC'
import json,pathlib,subprocess,sys,time
started=time.monotonic();deadline=started+120
nics={p.name for p in pathlib.Path('/sys/class/infiniband').iterdir()}
while True:
 occupied={}
 for kind in ('ctx','qp'):
  r=subprocess.run(['rdma','-j','resource','show',kind],capture_output=True,text=True,timeout=15)
  assert r.returncode==0,'RDMA occupancy unknown: '+kind
  owners=sorted({int(x['pid']) for x in json.loads(r.stdout) if int(x.get('pid',0))>0 and str(x.get('ifname',x.get('dev',''))) in nics})
  if owners:occupied[kind]=owners
 if not occupied:break
 assert time.monotonic()<deadline,'RDMA occupied after bounded wait: '+json.dumps(occupied)
 time.sleep(2)
receipt={'ready':True,'wait_seconds':round(time.monotonic()-started,3),'ctx_user_pids':[],'qp_user_pids':[]}
(pathlib.Path(sys.argv[1])/('operator-full-'+sys.argv[2]+'-rdma-ready.json')).write_text(json.dumps(receipt))
NIC
# 保持逐rank顺序传递实际网卡名，避免名称排序改变设备映射。
mapfile -t nics < <(python3 -c 'import json,sys;sys.stdout.write("".join(x+"\n" for x in json.loads(sys.argv[1])))' "$nics_json")
profile_args=()
if [ "${#nics[@]}" -gt 0 ]; then
 test "${#nics[@]}" = 16
 profile_args+=(--nics "${nics[@]}")
fi
if [ "$trace_all" = true ]; then profile_args+=(--trace-all-rounds); fi
if [ "$bs" != 512 ]; then profile_args+=(--bs "$bs"); fi
if [ "$profile_mode" = core-total ]; then profile_args+=(--profile-mode core-total); fi
if [ "$receiver_quiet_us" != 0 ]; then profile_args+=(--receiver-quiet-us "$receiver_quiet_us"); fi
clock_args=()
if [ "$clock_aligned" = true ]; then
 clock_args=(--clock-models "$root/operator-full-$trial-clock/clock-calibration"
  --clock-kernel "$root/dispatch-build/ubx_clock_wait.o")
 if [ "$profile_mode" = standard ]; then clock_args+=(--trace-first-round); fi
fi
python3 "$root/source/dispatch/dispatch-release/tests/hardware/run_operator_full.py" \
 --worker "$root/dispatch-build/ubx_operator_full_test" \
 --kernel "$root/dispatch-build/ubx_operator_head.o" --fixture "$fixture" \
 --barrier-kernel "$root/dispatch-build/ubx_dispatch_round_barrier.o" \
 --output "$root/operator-full-$trial" --timeout 1800 "${profile_args[@]}" "${clock_args[@]}" \
 > "$root/operator-full-$trial-run.log" 2>&1
'''

QUERY = r'''import hashlib,json,pathlib,re,sys
root=pathlib.Path(sys.argv[1]);trial=sys.argv[2];folder=root/('operator-full-'+trial)
out={'evidence':str(folder),'summary':None}
p=root/('operator-full-'+trial+'-rdma-ready.json')
if p.is_file():out['rdma_ready']=json.loads(p.read_text())
summary=folder/'summary.json'
if summary.is_file():
 data=json.loads(summary.read_text());out['summary']={k:v for k,v in data.items() if k not in ('ranks','traces')}
 if 'cases' in out['summary']:
  out['summary']['cases']=[{k:v for k,v in case.items() if k not in ('ranks','traces')} for case in data['cases']]
logs={}
for path in [root/('operator-full-'+trial+'-run.log'),*sorted(folder.rglob('rank*.log'))]:
 if not path.is_file():continue
 lines=path.read_text(errors='replace').splitlines()
 hits=[re.sub(r'[\x00-\x1f\x7f]',' ',line)[-340:] for line in lines if re.search(r'error|fail|timeout|mismatch|invalid|requires|overflow',line,re.I)]
 if hits:logs[str(path.relative_to(root))]=list(dict.fromkeys(hits[:1]+hits[-1:]))
out['logs']=logs
out['round_records']={str(p.relative_to(folder)):len(p.read_text().splitlines()) for p in sorted(folder.rglob('rank*.jsonl')) if 'trace' not in p.name}
traces=sorted(folder.rglob('rank*.jsonl.trace.jsonl'));out['trace_count']=len(traces)
out['trace_records']={p.name:len(p.read_text().splitlines()) for p in traces}
out['artifacts']={}
for name in ('ubx_operator_head.o','ubx_dispatch_round_barrier.o','libubx_dispatch_host.so','ubx_operator_full_test','ubx_clock_wait.o','ubx_clock_calibrate'):
 p=root/'dispatch-build'/name
 if p.is_file():out['artifacts'][name]={'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
p=root/'operator-source-equivalence.json'
if p.is_file():out['operator_source_equivalence']=json.loads(p.read_text())
print(json.dumps(out,separators=(',',':')))
'''


def main():
    parser = argparse.ArgumentParser();parser.add_argument('--args-file', required=True)
    args_file = Path(parser.parse_args().args_file).resolve()
    args = json.loads(args_file.read_text(encoding='utf-8'))
    revision, operator_revision = args['revision'], args['operator_revision']
    assert all(re.fullmatch('[0-9a-f]{40}', value) for value in (revision, operator_revision))
    host, trial = args['host'], args.get('trial', 'trial1')
    assert host in ('root@90.90.93.184', 'root@90.90.93.79', 'root@90.90.93.188') and re.fullmatch('trial[0-9]+', trial)
    root, operator_root = ('/root/ubx-ep16-urma-'+value[:12] for value in (revision, operator_revision))
    folder = Path(__file__).resolve().parent
    run = None
    if not args.get('saved_only', False):
        inventory = {'version': 1, 'defaults': {'user': 'root', 'devices': list(range(16)),
                     'probe_timeout_seconds': 30},
                     'environments': [{'name': 'operator-full', 'host': host.split('@')[1]}]}
        env_file = Path('operator-full-env-list.json');env_file.write_text(json.dumps(inventory), encoding='utf-8')
        check_idle(folder,args,env_file,'operator-full-idle')
        if args.get('clock_aligned', False):
            previous = sys.argv
            try:
                sys.argv = [str(folder/'operator_full_clock_calibrate.py'), '--args-file',
                            str(args_file)]
                runpy.run_path(str(folder/'operator_full_clock_calibrate.py'), run_name='__main__')
            finally:
                sys.argv = previous
            # 校准子进程退出后，按用户授权再清理一次期间新进入的占用；独立receipt保留信号记录。
            if args.get('clear_occupants',False):
                label='operator-full-'+revision[:12]+'-'+trial+'-post-clock-release'
                released=remote(host,['python3','-I','-',label,'root-'+host.rsplit('.',1)[1]]+(['allow-npu-query-unknown'] if args.get('allow_unknown_npu_query') else []),
                    (folder/'shared24/release_devices79.py').read_bytes(),timeout=160)
                Path(label+'.green.log').write_bytes(released.stdout+released.stderr)
                assert released.returncode==0,'post-calibration resource cleanup failed; full operator not launched'
                assert json.loads(released.stdout)['ready'] is True
            # Calibration children have exited; wait for their contexts to disappear.
            check_idle(folder,args,env_file,'operator-full-post-clock-idle')
        for key in ('cann_env','rootinfo','fixture'):
            assert str(args[key]).startswith('/') and '\n' not in args[key]
        bs=args.get('bs',512);assert bs in (32,64,128,256,512)
        receiver_quiet_us=args.get('receiver_quiet_us',0);assert receiver_quiet_us in (0,10,20)
        profile_mode = args.get('profile_mode','standard')
        assert profile_mode in ('standard','core-total')
        expected = args.get('expected_operator_changes', [])
        assert isinstance(expected,list) and set(expected) <= {'host/operator_full.cpp','include/ubx/operator_full_launch.h','include/ubx/operator_full_receiver.h','include/ubx/operator_head_wqe.h','include/ubx/operator_head_plan.h','kernel/operator_head.cpp','include/ubx/operator_full.h','include/ubx/operator_full_sync.h','kernel/dispatch.cpp','include/ubx/ep16_receiver_control.h','include/ubx/operator_full_trace.h','include/ubx/operator_full_relay.h','include/ubx/ep16_flag_pipeline.h','include/ubx/receiver_engine.h'}
        command = ['bash','-s','--',root,operator_root,trial,args['cann_env'],args['rootinfo'],args['fixture'],json.dumps(expected),json.dumps(bool(args.get('clock_aligned',False))),profile_mode,str(bs),str(receiver_quiet_us),json.dumps(args.get("nics",[])),json.dumps(args.get("trace_all_rounds",False))]
        run = remote(host, command, REMOTE.encode(), timeout=2100)
        Path('operator-full-'+trial+'.green.log').write_bytes(run.stdout+run.stderr)
    saved = remote(host, ['python3','-',root,trial], QUERY.encode(), timeout=120)
    Path('operator-full-'+trial+'-saved.green.log').write_bytes(saved.stdout+saved.stderr)
    assert saved.returncode==0, 'saved result read failed; green log retained'
    output = json.loads(saved.stdout)
    output.update(revision=revision, operator_revision=operator_revision, host=host,
                  saved_only=args.get('saved_only',False), remote_exit=run.returncode if run else None)
    if run and run.returncode and not output['logs']:
        output['launch_error']=(run.stdout+run.stderr).decode(errors='replace')[-1200:]
    value = json.dumps(output, separators=(',',':'));assert len(value.encode())<26000
    Path('operator-full-'+revision[:12]+'-'+trial+'.green.json').write_text(value, encoding='utf-8')
    print(value)
    raise SystemExit(0 if args.get('saved_only') or (run.returncode==0 and output['summary']) else 10)


if __name__ == '__main__':
    main()
