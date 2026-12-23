"""固定源码构建上的首次 EP16 预填矩阵测试，运行状态与性能结果分开保存。"""
import datetime
import ctypes
import platform
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import time
ROOT=Path(__file__).resolve().parent
REVISION='7b963a6534a19fd1c6a25ec22cd5232113aa4f89'
OLD=Path('/root/ubx79-74a12b6-KT2oHFa3')

# 旧 Python 可能未编译 pidfd 封装；仍通过 Linux pidfd 发信号，避免退回可重用 PID。
def pidfd_open(pid):
    if hasattr(os,'pidfd_open'):return os.pidfd_open(pid)
    assert platform.machine() in ('x86_64','aarch64'),'Unsupported pidfd syscall architecture'
    libc=ctypes.CDLL(None,use_errno=True);libc.syscall.restype=ctypes.c_long
    fd=libc.syscall(ctypes.c_long(434),ctypes.c_int(pid),ctypes.c_uint(0))
    if fd<0:
        error=ctypes.get_errno();raise OSError(error,os.strerror(error))
    return int(fd)

def pidfd_signal(fd,sig):
    if hasattr(signal,'pidfd_send_signal'):return signal.pidfd_send_signal(fd,sig)
    assert platform.machine() in ('x86_64','aarch64'),'Unsupported pidfd syscall architecture'
    libc=ctypes.CDLL(None,use_errno=True);libc.syscall.restype=ctypes.c_long
    rc=libc.syscall(ctypes.c_long(424),ctypes.c_int(fd),ctypes.c_int(sig),ctypes.c_void_p(),ctypes.c_uint(0))
    if rc<0:
        error=ctypes.get_errno();raise OSError(error,os.strerror(error))

# 已知失败在首次清理时且还未创建 attempt；复用构建前核对这些状态，不盲重放。
def check_clos48_state():
    status=json.loads((ROOT/'build-status.json').read_text())
    assert status=={'configure':0,'compile':0},'Existing build did not finish successfully'
    # 原实验必须已正常结束；新复测使用独立目录和结果文件，保留旧证据。
    previous=json.loads((ROOT/'verified-retest1-result.json').read_text())
    assert previous['revision']==REVISION and previous['requested_case_passed']
    assert previous['wqe_order']=='shuffle' and previous['shuffle_seed']==20261223
    assert previous['clos_shared_jettys_per_rank']==32 and previous['tokens_per_wqe']==8
    assert previous['artifact_sha256']==json.loads((ROOT/'build-artifacts.json').read_text())
    baseline=ROOT/'clos-shuffle32-retest1-attempt-20261223T173941'
    assert previous['attempt']==str(baseline)
    receipt=json.loads((baseline/'receipt.json').read_text())
    assert receipt['state']=='EXITED' and receipt['exit_code']==0
    assert not list(ROOT.glob('clos-shuffle48-attempt-*')),'Retest already started; inspect receipt before repeating'
    assert not (ROOT/'verified-clos48-shuffle-result.json').exists(),'Retest result already exists'

    programs={str(ROOT/'build/ubx_ep16_mixed'),str(ROOT/'source/dispatch/stage1/tests/hardware/run_mixed.py'),str(ROOT/'mixed_clos32_shuffle_server.py'),str(ROOT/'mixed_clos32_shuffle_retest1_server.py'),str(ROOT/'mixed_clos48_shuffle_server.py')}
    active=[]
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit() or int(proc.name)==os.getpid():continue
        try:argv=proc.joinpath('cmdline').read_bytes().decode(errors='replace').split(chr(0))
        except (FileNotFoundError,PermissionError,ProcessLookupError):continue
        if programs.intersection(argv):active.append(int(proc.name))
    assert not active,'Previous task process still active: '+str(active)
    # 两种 pidfd 路径只对自身使用信号 0，先确认可用再进入占用清理。
    fd=pidfd_open(os.getpid())
    try:pidfd_signal(fd,0)
    finally:os.close(fd)
    print(json.dumps({'clos48_preflight_passed':True,'reused_verified_build':True,
        'baseline_receipt_exit':0,'task_processes':[],
        'pidfd_open_backend':'python' if hasattr(os,'pidfd_open') else 'linux_syscall',
        'pidfd_signal_backend':'python' if hasattr(signal,'pidfd_send_signal') else 'linux_syscall'}),flush=True)

def free_port():
    for base in range(36000,60000,320):
        probes=[]
        try:
            for p in [base,base+4,base+8,base+9,base+10,base+11,base+208]:
                s=socket.socket();probes.append(s);s.bind(('127.0.0.1',p))
        except OSError:continue
        else:return base
        finally:
            for s in probes:s.close()
    raise RuntimeError('No free bootstrap block')

def occupiers():
    result={}
    for dev in range(16):
        p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(dev)],capture_output=True,text=True,timeout=8)
        ids=[int(x) for x in re.findall(r'Process id\s*:\s*(\d+)',p.stdout)]
        assert p.returncode==0 and (ids or 'No process in device' in p.stdout)
        if ids:result[dev]=ids
    return result

# 只沿当前占卡 HCCL worker 的父链查找已确认的测试启动器；不触及上层 shell/SSH。
def stop_restarting_test_launchers():
    expected=Path('/home/w30083532/AAA-TEST-KIT')
    def identity(pid):
        proc=Path('/proc',str(pid))
        parts=proc.joinpath('stat').read_text().rsplit(')',1)[1].split()
        return dict(pid=pid,parent=int(parts[1]),start=parts[19],
            exe=str(proc.joinpath('exe').readlink()),cwd=str(proc.joinpath('cwd').readlink()),
            args=proc.joinpath('cmdline').read_bytes().decode(errors='replace').split(chr(0)),
            cgroup=proc.joinpath('cgroup').read_text())
    protected={os.getpid()};parent=os.getppid()
    while parent>1 and parent not in protected:
        protected.add(parent)
        parent=int(Path('/proc',str(parent),'stat').read_text().rsplit(')',1)[1].split()[1])
    roots={}
    for pid in {p for ids in occupiers().values() for p in ids}:
        try:worker=identity(pid)
        except OSError:continue
        if '/hccl_test/bin/' not in worker['exe'] or not worker['exe'].endswith('_test'):continue
        parent=worker['parent'];seen=set()
        for _ in range(10):
            if parent<=1 or parent in seen:break
            seen.add(parent)
            try:v=identity(parent)
            except OSError:break
            if Path(v['exe']).name in ('sshd','systemd','init'):break
            scripts=[str((Path(v['cwd'])/a).resolve()) for a in v['args'][1:] if a.endswith('.py') and not any(c.isspace() for c in a)]
            if Path(v['exe']).name.startswith('python') and v['cwd']==str(expected) and str(expected/'runner.py') in scripts:
                roots[parent]=v;break
            parent=v['parent']
    for root_pid,root_id in roots.items():
        handles={};stopped=set();finished=False
        def audit(v,sig):
            with (ROOT/'launcher-cleanup.jsonl').open('a') as f:
                f.write(json.dumps(dict(pid=v['pid'],parent=v['parent'],exe=v['exe'],cwd=v['cwd'],start=v['start'],signal=sig.name))+'\n')
                f.flush();os.fsync(f.fileno())
        def acquire(v):
            assert v['pid'] not in protected and '/system.slice/' not in v['cgroup']
            assert Path(v['exe']).name not in ('sshd','systemd','init','sudo','su')
            fd=pidfd_open(v['pid'])
            try:
                now=identity(v['pid'])
                assert (now['start'],now['exe'])==(v['start'],v['exe']),'Process identity changed'
            except BaseException:os.close(fd);raise
            handles[v['pid']]=(fd,v)
        try:
            acquire(root_id)
            # 先暂停会重启测试的父启动器，再冻结其现存子树，避免清理时继续派生新 worker。
            audit(root_id,signal.SIGSTOP);pidfd_signal(handles[root_pid][0],signal.SIGSTOP);stopped.add(root_pid)
            for _ in range(3):
                children={}
                for proc in Path('/proc').iterdir():
                    if not proc.name.isdigit():continue
                    try:
                        words=proc.joinpath('stat').read_text().rsplit(')',1)[1].split()
                        children.setdefault(int(words[1]),[]).append(int(proc.name))
                    except (OSError,ValueError):continue
                pending=[root_pid];descendants=[]
                while pending:
                    current=pending.pop(0)
                    for pid in children.get(current,[]):
                        descendants.append(pid);pending.append(pid)
                new=[pid for pid in descendants if pid not in handles]
                if not new:break
                for pid in new:
                    try:
                        v=identity(pid);acquire(v)
                        audit(v,signal.SIGSTOP);pidfd_signal(handles[pid][0],signal.SIGSTOP);stopped.add(pid)
                    except (FileNotFoundError,ProcessLookupError):continue
            # SIGTERM 后恢复执行让进程正常退出；最多三秒后仅向同一 pidfd 补发 SIGKILL。
            for pid,(fd,v) in handles.items():
                try:audit(v,signal.SIGTERM);pidfd_signal(fd,signal.SIGTERM);pidfd_signal(fd,signal.SIGCONT)
                except ProcessLookupError:pass
            time.sleep(3)
            for pid,(fd,v) in handles.items():
                try:
                    pidfd_signal(fd,0);audit(v,signal.SIGKILL);pidfd_signal(fd,signal.SIGKILL)
                except ProcessLookupError:pass
            finished=True
            print(json.dumps({'stopped_restarting_test_launcher':root_pid,'test_tree_processes':len(handles)}),flush=True)
        finally:
            for pid,(fd,v) in handles.items():
                if not finished and pid in stopped:
                    try:pidfd_signal(fd,signal.SIGCONT)
                    except ProcessLookupError:pass
                os.close(fd)

def cleanup_occupiers():
    # 用户已授权清理占用。只处理实时 NPU 占用且能确认身份的测试 worker，使用 pidfd 避免 PID 重用。
    protected={os.getpid()}
    parent=os.getppid()
    while parent>1 and parent not in protected:
        protected.add(parent)
        parent=int(Path('/proc',str(parent),'stat').read_text().rsplit(')',1)[1].split()[1])
    audit=ROOT/'occupant-cleanup.jsonl'
    for attempt in range(3):
        busy=occupiers()
        if not busy:
            print(json.dumps({'idle_devices':list(range(16))}),flush=True);return
        handles=[]
        for pid in sorted({pid for ids in busy.values() for pid in ids}):
            try:
                proc=Path('/proc',str(pid))
                exe=str(proc.joinpath('exe').readlink())
                cwd=str(proc.joinpath('cwd').readlink())
                argv=proc.joinpath('cmdline').read_bytes().decode(errors='replace').split(chr(0))
                cgroup=proc.joinpath('cgroup').read_text()
                start=proc.joinpath('stat').read_text().rsplit(')',1)[1].split()[19]
            except OSError:continue
            known=('/hccl_test/bin/' in exe and exe.endswith('_test')) or (
                Path(exe).name.startswith('python') and cwd.endswith('/testscript') and
                any(x.endswith('.py') for x in argv[1:]) and '-c' not in argv)
            assert known and pid not in protected and '/system.slice/' not in cgroup and str(ROOT) not in ' '.join(argv), 'Occupied by unclassified or current task process: '+str(pid)
            try:fd=pidfd_open(pid)
            except ProcessLookupError:continue
            now=proc.joinpath('stat').read_text().rsplit(')',1)[1].split()[19]
            if now!=start:os.close(fd);continue
            handles.append((pid,fd,exe,start))
        for sig in (signal.SIGTERM,signal.SIGKILL):
            for pid,fd,exe,start in handles:
                record=dict(pid=pid,exe=exe,start=start,signal=sig.name)
                with audit.open('a') as h:h.write(json.dumps(record)+'\n');h.flush();os.fsync(h.fileno())
                try:pidfd_signal(fd,sig)
                except ProcessLookupError:pass
            if handles:time.sleep(3)
        for _,fd,_,_ in handles:os.close(fd)
    assert not occupiers(),'Target devices still occupied after bounded cleanup'

# 从已有原始计时生成逐轮共同窗口；不改变测量代码、计时或 WQE 计划。
def round_windows(output,jettys=32):
    import decimal
    from run_mixed import correct,stats
    data=[[json.loads(line) for line in (output/f'rank{rank}.timings.jsonl').read_text().splitlines()] for rank in range(16)]
    models=[json.loads((output/f'rank{rank}.timings.jsonl.clock.json').read_text()) for rank in range(16)]
    result=[]
    with decimal.localcontext() as ctx:
        ctx.prec=40
        for r in range(10,60):
            windows=[(correct(models[rank],q['doorbell']),correct(models[rank],q['cqe']))
                for rank in range(16) for q in data[rank][r]['queues'] if q['kind']==0 and q['bytes']>0]
            assert len(windows)==16*jettys
            result.append(float(max(e for b,e in windows)-min(b for b,e in windows))/1000)
    return result,stats(result)

def main():
    deployment=json.loads((ROOT/'deployment.json').read_text());assert deployment['revision']==REVISION
    artifacts=json.loads((ROOT/'build-artifacts.json').read_text())
    for name,h in artifacts.items():assert hashlib.sha256((ROOT/'build'/name).read_bytes()).hexdigest()==h
    for name,h in deployment['files'].items():assert hashlib.sha256((ROOT/'source'/name).read_bytes()).hexdigest()==h
    routes=json.loads((ROOT/'verified-route-map.json').read_text());assert len(routes)==16
    check_clos48_state()
    # 对照只允许同一 SQ 内改变完整 WQE 顺序；不改变其操作集合或数据量。
    from collections import Counter
    from tempfile import TemporaryDirectory
    sys.path.insert(0,str(ROOT/'source/dispatch/stage1/tests/hardware'))
    from mixed_layout import compile_layout,write_plan
    case=ROOT/'source/dispatch/stage1/fixtures/ep16-bs512-seed20261109.json'
    a=compile_layout(case,8,48,'target')
    b=compile_layout(case,8,48,'shuffle',20261223)
    c=compile_layout(case,8,32,'shuffle',20261223)
    def operations(queue):
        return Counter((op['peer'],op['source_offset'],op['target_offset'],op['bytes']) for op in queue['ops'])
    changed=0;first_before=Counter();first_after=Counter();plan_hashes={}
    for before,after in zip(a,b):
        for key in ('send','receive','send_stride','receive_stride'):assert before[key]==after[key]
        for qa,qb in zip(before['queues'],after['queues']):
            assert operations(qa)==operations(qb)
            for key in ('kind','qp','peer','bytes'):assert qa[key]==qb[key]
            if qa['kind']==0 and qa['ops']:
                changed+=qa['ops']!=qb['ops']
                first_before[qa['ops'][0]['peer']]+=1;first_after[qb['ops'][0]['peer']]+=1
            else:assert qa==qb
    assert changed==766 and set(first_after)==set(range(16))
    # Jetty 池从 32 改为 48，逐 rank 汇总的完整 WQE 目标/地址/长度必须仍完全一致。
    for old_plan,new_plan in zip(c,b):
        for key in ('send','receive','send_stride','receive_stride'):assert old_plan[key]==new_plan[key]
        def rank_operations(plan):
            return sum((operations(q) for q in plan['queues'] if q['kind']==0),Counter())
        assert rank_operations(old_plan)==rank_operations(new_plan)
    histogram=Counter(op['bytes']//4096 for plan in b for q in plan['queues'] if q['kind']==0 for op in q['ops'])
    assert sum(histogram.values())==4371 and sum(k*v*4096 for k,v in histogram.items())==142389248
    # 保存预期序列化计划的哈希，运行后核对控制器确实用了新排列。
    with TemporaryDirectory(prefix='shuffle-plan-check-',dir=str(ROOT)) as temporary:
        for rank,plan in enumerate(b):
            path=Path(temporary)/f'rank{rank}.plan';write_plan(plan,path,60)
            plan_hashes[str(rank)]=hashlib.sha256(path.read_bytes()).hexdigest()
            baseline=ROOT/'clos-shuffle32-retest1-attempt-20261223T173941/output'/f'rank{rank}.plan'
            old_path=Path(temporary)/f'old-rank{rank}.plan';write_plan(c[rank],old_path,60)
            assert hashlib.sha256(old_path.read_bytes()).hexdigest()==hashlib.sha256(baseline.read_bytes()).hexdigest()
    (ROOT/'shuffle-clos48-plan-check.json').write_text(json.dumps(dict(seed=20261223,changed_queues=changed,
        first_before=dict(first_before),first_after=dict(first_after),plan_sha256=plan_hashes),indent=2))
    stop_restarting_test_launchers()
    cleanup_occupiers()
    p=subprocess.run(['bash','-c','source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null && env -0'],capture_output=True,timeout=20)
    assert p.returncode==0
    env=dict(x.split('=',1) for x in p.stdout.decode().split(chr(0)) if '=' in x)
    env={k:v for k,v in env.items() if not k.startswith('TILEXR_') and k not in ('ASCEND_VISIBLE_DEVICES','ASCEND_RT_VISIBLE_DEVICES')}
    runtime=json.loads((ROOT/'private-runtime.json').read_text())
    assert hashlib.sha256(Path(runtime['library']).read_bytes()).hexdigest()==runtime['sha256']=='b4cbfd2d1566d57c510f9c9ce1f5f511cb51490ed54bf15480e58c3fbbd8cb41'
    hccp=Path('/root/selfgz182118911890/run_package/hcomm/x86_64-linux/lib64/libra.so')
    assert hashlib.sha256(hccp.read_bytes()).hexdigest()=='2dfe7a5d97efab98a38ce666c94bcc3f6a4f474d58cf14a4b342981523ee28e0'
    rootinfo=Path(json.loads((OLD/'fresh-rootinfo-latest.json').read_text())['rootinfo'])
    assert hashlib.sha256(rootinfo.read_bytes()).hexdigest()=='3bc281512f4742dd4b20e8e8d1214650058e180251bcf65de1552f6268f2e5b5'
    env['TILEXR_UDMA_ROOTINFO_PATH']=str(rootinfo)
    env['LD_LIBRARY_PATH']=':'.join([str(Path(runtime['library']).parent),str(hccp.parent),env.get('LD_LIBRARY_PATH','')])
    env.update(ASCEND_GLOBAL_LOG_LEVEL='3',ASCEND_SLOG_PRINT_TO_STDOUT='1')
    attempt=ROOT/('clos-shuffle48-attempt-'+datetime.datetime.now().strftime('%Y%m%dT%H%M%S'))
    attempt.mkdir()
    output=attempt/'output'
    env['ASCEND_PROCESS_LOG_PATH']=str(attempt/'runtime-logs')
    release=ROOT/'source/dispatch/stage1'
    cmd=[sys.executable,str(release/'tests/hardware/run_mixed.py'),'--build',str(ROOT/'build'),
         '--output',str(output),'--case',str(release/'fixtures/ep16-bs512-seed20261109.json'),
         '--clock-install',str(OLD/'clock-install'),'--port',str(free_port()),'--tokens-per-wqe','8','--warmup','10','--measured','50','--clos-only','--clos-jettys','48','--wqe-order','shuffle','--shuffle-seed','20261223']
    receipt=dict(revision=REVISION,attempt=str(attempt),state='RUNNING',kind='prefilled_matrix_no_relay_dependency')
    receipt_file=attempt/'receipt.json'
    receipt_file.write_text(json.dumps(receipt,indent=2));(ROOT/'current-attempt.json').write_text(json.dumps(receipt))
    with (attempt/'controller.log').open('wb') as stream:
        proc=subprocess.Popen(cmd,env=env,stdout=stream,stderr=subprocess.STDOUT,start_new_session=True)
        receipt['pid']=proc.pid;receipt_file.write_text(json.dumps(receipt,indent=2))
        start=time.monotonic()
        while True:
            try:code=proc.wait(timeout=10);break
            except subprocess.TimeoutExpired:
                print(json.dumps({'heartbeat':True,'attempt':str(attempt),'elapsed_s':round(time.monotonic()-start,1)}),flush=True)
                if time.monotonic()-start<570:continue
                os.killpg(proc.pid,signal.SIGTERM)
                try:proc.wait(timeout=8)
                except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait()
                code=124;break
    receipt.update(state='EXITED',exit_code=code);receipt_file.write_text(json.dumps(receipt,indent=2))
    if code:
        lines=(attempt/'controller.log').read_text(errors='replace').splitlines()
        evidence={'failed':receipt,'controller_tail':lines[-8:],'logs':[]}
        for f in sorted(output.glob('rank*.log')):
            v=f.read_text(errors='replace').splitlines()
            markers=[x for x in v if 'MIXED_DOMAIN_' in x]
            errors=[x for x in v if '[ERROR]' in x or (not x.startswith('[') and any(z in x.lower() for z in ['failed', 'mismatch', 'invalid', 'timed out', 'create traffic domain']))]
            evidence['logs'].append(dict(name=f.name,domains=markers[-4:],errors=errors[-3:]))
        print(json.dumps(evidence)[:14000],flush=True);raise SystemExit(code)
    summary=json.loads((output/'summary.json').read_text())
    assert summary['payload_verified'] and summary['worker_exit_checked'] and summary['system']['total']['bytes']==142389248
    assert summary['cores_per_rank']==48 and summary['total_jettys_per_rank']==96
    assert len(summary['per_jetty'])==768 and summary['active_jettys_per_rank']==48
    assert summary['traffic_mode']=='clos_only' and summary['mesh_quiet_verified']
    assert summary['system']['Mesh']['bytes']==0 and all(x['kind']==0 for x in summary['per_jetty'])
    assert summary['system']['total']==summary['system']['CLOS']
    assert summary['wqe_order']=='shuffle' and summary['shuffle_seed']==20261223
    for rank in range(16):
        assert hashlib.sha256((output/f'rank{rank}.plan').read_bytes()).hexdigest()==plan_hashes[str(rank)]
    assert artifacts['ubx_ep16_mixed.o']=='7bd202ddbd199c8fd35ed896839292d94463ff26c7b9c1a1d4549c72ef87456d'
    # 汇总独立 worker 的验证标记，防止只用计时元数据推断 Mesh 静默。
    for rank in range(16):
        log=(output/f'rank{rank}.log').read_text(errors='replace')
        assert f'MIXED_VERIFIED rank={rank} queues=96 active_queues=48 clos_jettys=48 mesh_quiet_verified=1 rounds=60' in log
    previous=json.loads((ROOT/'verified-retest1-result.json').read_text())
    previous_rounds,previous_stats=round_windows(Path(previous['summary']).parent)
    retest_rounds,retest_stats=round_windows(output,48)
    for key in ('min','mean','median','max'):
        assert abs(previous_stats[key]-previous['system']['CLOS']['duration_us'][key])<1e-6
        assert abs(retest_stats[key]-summary['system']['CLOS']['duration_us'][key])<1e-6
    previous_rank_mean=sum(r['CLOS']['send_GBps']['mean'] for r in previous['per_rank'])/16
    compact=dict(revision=REVISION,experiment=summary['experiment'],requested_case_passed=True,requested_48jetty_case_passed=True,reused_verified_build=True,
        rootinfo=str(rootinfo),workspace=str(ROOT),attempt=str(attempt),artifact_sha256=artifacts,
        tokens_per_wqe=8,warmup=10,measured=50,cores_per_rank=48,traffic_mode=summary['traffic_mode'],
        mesh_quiet_verified=True,active_jettys_per_rank=48,mesh_data_enabled=False,
        clos_shared_jettys_per_rank=48,mesh_jettys_per_peer=16,sender_cores_per_rank=48,
        system=summary['system'],per_rank=summary['per_rank'],payload_verified=True,worker_exit_checked=True,
        wqe_multiset_unchanged=True,per_queue_wqe_multiset_unchanged=True,serialized_plan_verified=True,
        wqe_order='shuffle',shuffle_seed=20261223,changed_queue_count=changed,device_kernel_unchanged=True,
        first_wqe_destinations_before=dict(first_before),first_wqe_destinations_after=dict(first_after),
        wqes_per_round_all_ranks=4371,wqe_token_histogram_all_ranks=dict(histogram),
        rank_mean_average_GBps=sum(r['CLOS']['send_GBps']['mean'] for r in summary['per_rank'])/16,
        rounds_measured=list(range(10,60)),round_system_duration_us=retest_rounds,
        slow_round_threshold_us=80,slow_rounds_over_80us=[r+10 for r,v in enumerate(retest_rounds) if v>80],
        previous_run_system=previous['system']['CLOS'],previous_rank_mean_average_GBps=previous_rank_mean,
        previous_clos_shared_jettys_per_rank=32,wqe_multiset_unchanged_from_32jettys=True,
        previous_round_system_duration_us=previous_rounds,
        previous_slow_rounds_over_80us=[r+10 for r,v in enumerate(previous_rounds) if v>80],
        summary=str(output/'summary.json'),max_poll_gap_us=max(x['max_poll_gap_us']['max'] for x in summary['per_jetty']))
    (ROOT/'verified-clos48-shuffle-result.json').write_text(json.dumps(compact,indent=2))
    print(json.dumps(compact),flush=True)
if __name__=='__main__':main()
