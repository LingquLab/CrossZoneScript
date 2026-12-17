"""仅恢复已有性能结果的导出，或等待统一锁可用后接续尚未执行的profiling。"""
import argparse
import json
from pathlib import Path
import shlex
import sys

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parent/'pod2_32')]
import rank_offset1217 as perf
import rank_offset_profile1217 as profile
import rank_offset_collect1217 as collector
import tilexr1216_ep16 as driver
from rank_offset_contract1217 import once


def export_saved_performance():
    driver.OUTPUT=perf.OUTPUT
    saved=perf.progress()
    assert not saved['controller_running'] and saved['controller_state']['status']=='EXITED'
    assert saved['controller_state']['exit_code']==0 and len(saved['completed'])==1
    assert saved['nodes']==[58,59] and saved['completed'][0]['phase']=='perf'
    # 原测试不重跑；跳过已经存在的失败导出目录，使用独立归档名。
    collector.EXPORT_ID_PREFIX='ror-'
    collector.EXPORTER_SOURCE=None
    perf.export(saved)
    print(json.dumps(dict(stage='SAVED_PERFORMANCE_EXPORT_RECOVERED',new_npu_tests=0,tests_reexecuted=False)),flush=True)
    return 0


def wait_and_profile():
    driver.OUTPUT=profile.OUTPUT
    assert (profile.OUTPUT/'setup-receipt.json').is_file(),'PROFILE_SETUP_MUST_ALREADY_EXIST'
    saved=profile.status()
    assert not saved['controller_running'],'PROFILE_CONTROLLER_ALREADY_RUNNING'
    if saved['completed']:
        profile.export(saved);return 0
    original=profile.sources()['controller1217.py']
    candidate=once(original,"raise SystemExit(execute('profile',immediate=True))","raise SystemExit(execute('profile',immediate=False))")
    candidate=once(candidate,'        rows=idle_snapshot()','        rows=idle_snapshot(selected if selected else [58,59])')
    compile(candidate,'profile_wait02_controller.py','exec')
    program='import fcntl,json,os,pathlib,sys\nrecipe=pathlib.Path('+repr(str(profile.REMOTE))+')\n'
    program+='original='+repr(original)+'\ncandidate='+repr(candidate)+'\n'
    program+='''report=recipe.parent/'reports/profile'
assert (recipe/'controller1217.py').read_text()==original,'PROFILE_CONTROLLER_CHANGED'
assert not (report/'complete.json').exists(),'PROFILE_COMPLETED_BEFORE_WAIT_RETRY'
case='sentinel-16p-bs256-pod3rankprofile1217-tokenmajor-profile-mte'
assert not (report/(case+'-results.json')).exists(),'EXISTING_NODE_RESULTS_REQUIRE_INSPECTION'
lock=(report/'controller.lock').open('a')
fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
state=json.loads((report/'controller-state.json').read_text())
assert state['status']=='EXITED' and state['exit_code']==3,'RETRY_ONLY_PREVIOUS_IDLE_GATE_EXIT'
assert json.loads((report/'nodes.json').read_text())==[58,59]
for process in pathlib.Path('/proc').iterdir():
 if not process.name.isdigit():continue
 try:arguments=(process/'cmdline').read_bytes().split(b'\\0')
 except (FileNotFoundError,PermissionError,ProcessLookupError):continue
 assert not any(str(recipe/name).encode() in arguments for name in ('controller1217.py','profile_wait02_controller.py')),'PROFILE_CONTROLLER_PROCESS_STILL_RUNNING'
target=recipe/'profile_wait02_controller.py'
assert not target.exists() or target.read_text()==candidate
target.write_text(candidate)
print(json.dumps(dict(stage='RANK_OFFSET_PROFILE_IDLE_WAIT_READY',nodes=[58,59],host_lock='/tmp/megamoe-eight-npu.lock',
 new_npu_tests_so_far=0,processes_stopped=0)),flush=True)
lock.close()
os.execv(sys.executable,[sys.executable,str(target),'--phase','profile'])
'''
    code,_=driver.relay('python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())'),source=program,
        timeout=3300,label='profile-wait02-run')
    saved=profile.status()
    if code:return code
    assert len(saved['completed'])==1
    profile.export(saved);return 0


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=parser.parse_args();params=json.loads(args.args_file.read_text(encoding='utf-8'))
    assert params in ({'phase':'perf-export'},{'phase':'profile'})
    if params['phase']=='perf-export':return export_saved_performance()
    return wait_and_profile()


if __name__=='__main__':raise SystemExit(main())
