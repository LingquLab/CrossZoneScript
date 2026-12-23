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
REVISION='9300b8f0dec0cdf150ff3e067a53e3fac9d87901'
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
def check_wqe16_state():
    status=json.loads((ROOT/'build-status.json').read_text())
    assert status=={'configure':0,'compile':0},'Existing build did not finish successfully'
    # 8-token 样本必须正常结束，16-token 实验保留独立目录，不能覆盖或重放旧实验。
    prior=json.loads((ROOT/'verified-result.json').read_text())
    assert prior['revision']==REVISION and prior['requested_case_passed'] and prior['tokens_per_wqe']==8
    assert prior['traffic_mode']=='mixed' and prior['wqe_order']==prior['mesh_wqe_order']=='shuffle'
    assert prior['clos_shared_jettys_per_rank']==48 and prior['shuffle_seed']==20261223
    assert prior['artifact_sha256']==json.loads((ROOT/'build-artifacts.json').read_text())
    baseline=ROOT/'mixed-bothshuffle48-attempt-20261223T180156'
    assert prior['attempt']==str(baseline)
    receipt=json.loads((baseline/'receipt.json').read_text());assert receipt['state']=='EXITED' and receipt['exit_code']==0
    assert not list(ROOT.glob('mixed-bothshuffle48-wqe16-attempt-*')),'WQE16 attempt already exists; inspect receipt before repeating'
    assert not (ROOT/'verified-wqe16-result.json').exists(),'WQE16 result already exists'

    programs={str(ROOT/'build/ubx_ep16_mixed'),str(ROOT/'source/dispatch/stage1/tests/hardware/run_mixed.py'),str(ROOT/'mixed_bothshuffle48_server.py'),str(ROOT/'mixed_bothshuffle48_wqe16_server.py')}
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
    print(json.dumps({'wqe16_preflight_passed':True,'reused_verified_build':True,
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

# 分类共同窗口分别计算；总窗口包含两类的全部活跃队列，不将带宽相加。
def round_windows(output,kind=None):
    import decimal
    from run_mixed import correct,stats
    data=[[json.loads(line) for line in (output/f'rank{rank}.timings.jsonl').read_text().splitlines()] for rank in range(16)]
    models=[json.loads((output/f'rank{rank}.timings.jsonl.clock.json').read_text()) for rank in range(16)]
    result=[]
    with decimal.localcontext() as ctx:
        ctx.prec=40
        for r in range(10,60):
            windows=[(correct(models[rank],q['doorbell']),correct(models[rank],q['cqe']))
                for rank in range(16) for q in data[rank][r]['queues'] if q['bytes']>0 and (kind is None or q['kind']==kind)]
            assert len(windows)==(1536 if kind is None else 768)
            result.append(float(max(e for b,e in windows)-min(b for b,e in windows))/1000)
    return result,stats(result)

def main():
    deployment=json.loads((ROOT/'deployment.json').read_text());assert deployment['revision']==REVISION
    artifacts=json.loads((ROOT/'build-artifacts.json').read_text())
    for name,h in artifacts.items():assert hashlib.sha256((ROOT/'build'/name).read_bytes()).hexdigest()==h
    for name,h in deployment['files'].items():assert hashlib.sha256((ROOT/'source'/name).read_bytes()).hexdigest()==h
    routes=json.loads((ROOT/'verified-route-map.json').read_text());assert len(routes)==16
    check_wqe16_state()
    # 沿用上一组混合样本的完整流量和原生二进制，仅改变 WQE 合并数。
    previous=json.loads((ROOT/'verified-result.json').read_text())
    assert previous['artifact_sha256']==artifacts
    baseline_output=Path(previous['summary']).parent
    from collections import Counter
    from tempfile import TemporaryDirectory
    sys.path.insert(0,str(ROOT/'source/dispatch/stage1/tests/hardware'))
    from mixed_layout import compile_layout,write_plan
    case=ROOT/'source/dispatch/stage1/fixtures/ep16-bs512-seed20261109.json'
    a=compile_layout(case,16,48,'target')
    c=compile_layout(case,8,48,'shuffle',20261223,'shuffle')
    b=compile_layout(case,16,48,'shuffle',20261223,'shuffle')
    def operations(queue):
        return Counter((op['peer'],op['source_offset'],op['target_offset'],op['bytes']) for op in queue['ops'])
    changed=[0,0];histogram=[Counter(),Counter()];plan_hashes={}
    for original,old_group,both in zip(a,c,b):
        for key in ('send','receive','send_stride','receive_stride'):
            assert original[key]==old_group[key]==both[key]
        for qa,qb in zip(original['queues'],both['queues']):
            assert operations(qa)==operations(qb)
            for key in ('kind','qp','peer','bytes'):assert qa[key]==qb[key]
            kind=qa['kind'];histogram[kind].update(op['bytes']//4096 for op in qb['ops'])
            if kind==1:assert {op['peer'] for op in qb['ops']}=={qb['peer']}
            changed[kind]+=qa['ops']!=qb['ops']
        # 合并粒度不同，改为逐 4 KiB 核对目标、源地址、目标地址，不能比较完整 WQE 集合。
        def packet_coverage(plan,kind):
            return Counter((op['peer'],op['source_offset']+offset,op['target_offset']+offset)
                for q in plan['queues'] if q['kind']==kind for op in q['ops'] for offset in range(0,op['bytes'],4096))
        for kind in (0,1):assert packet_coverage(old_group,kind)==packet_coverage(both,kind)
    assert changed==[594,258]
    assert [sum(v.values()) for v in histogram]==[2200,1270]
    assert [sum(k*v*4096 for k,v in hist.items()) for hist in histogram]==[142389248,81666048]
    with TemporaryDirectory(prefix='mixed-plan-check-',dir=str(ROOT)) as temporary:
        for rank,plan in enumerate(b):
            path=Path(temporary)/f'rank{rank}.plan';write_plan(plan,path,60)
            plan_hashes[str(rank)]=hashlib.sha256(path.read_bytes()).hexdigest()
            old_path=Path(temporary)/f'old-rank{rank}.plan';write_plan(c[rank],old_path,60)
            assert hashlib.sha256(old_path.read_bytes()).hexdigest()==hashlib.sha256((baseline_output/f'rank{rank}.plan').read_bytes()).hexdigest()
    (ROOT/'both-shuffle-wqe16-plan-check.json').write_text(json.dumps(dict(seed=20261223,changed_queues=changed,
        record_coverage_identical_to_wqe8=True,plan_sha256=plan_hashes),indent=2))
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
    attempt=ROOT/('mixed-bothshuffle48-wqe16-attempt-'+datetime.datetime.now().strftime('%Y%m%dT%H%M%S'))
    attempt.mkdir()
    output=attempt/'output'
    env['ASCEND_PROCESS_LOG_PATH']=str(attempt/'runtime-logs')
    release=ROOT/'source/dispatch/stage1'
    cmd=[sys.executable,str(release/'tests/hardware/run_mixed.py'),'--build',str(ROOT/'build'),
         '--output',str(output),'--case',str(release/'fixtures/ep16-bs512-seed20261109.json'),
         '--clock-install',str(OLD/'clock-install'),'--port',str(free_port()),'--tokens-per-wqe','16','--warmup','10','--measured','50','--clos-jettys','48','--wqe-order','shuffle','--mesh-wqe-order','shuffle','--shuffle-seed','20261223']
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
    assert summary['payload_verified'] and summary['worker_exit_checked']
    assert summary['system']['total']['bytes']==224055296
    assert summary['system']['CLOS']['bytes']==142389248 and summary['system']['Mesh']['bytes']==81666048
    assert summary['cores_per_rank']==48 and summary['total_jettys_per_rank']==96
    assert len(summary['per_jetty'])==1536 and summary['active_jettys_per_rank']==96
    assert summary['traffic_mode']=='mixed' and summary['mesh_data_enabled']
    assert summary['wqe_order']==summary['mesh_wqe_order']=='shuffle' and summary['shuffle_seed']==20261223
    assert summary['tokens_per_wqe']==16
    for rank in range(16):
        assert hashlib.sha256((output/f'rank{rank}.plan').read_bytes()).hexdigest()==plan_hashes[str(rank)]
        log=(output/f'rank{rank}.log').read_text(errors='replace')
        assert f'MIXED_VERIFIED rank={rank} queues=96 active_queues=96 clos_jettys=48 mesh_quiet_verified=0 rounds=60' in log
    rounds={}
    for kind,name in ((0,'CLOS'),(1,'Mesh'),(None,'total')):
        values,stat=round_windows(output,kind)
        for key in ('min','mean','median','max'):assert abs(stat[key]-summary['system'][name]['duration_us'][key])<1e-6
        rounds[name]=values
    # 返回每 rank 各通道均值；完整分布和每队列时间戳仍保存在服务器，限制跨区消息大小。
    rank_means=[]
    for r in summary['per_rank']:
        item=dict(rank=r['rank'],device=r['device'])
        for name in ('CLOS','Mesh','total'):
            item[name]=dict(bytes=r[name]['bytes'],duration_us_mean=r[name]['duration_us']['mean'],send_GBps_mean=r[name]['send_GBps']['mean'])
        rank_means.append(item)
    compact=dict(revision=REVISION,experiment=summary['experiment'],requested_case_passed=True,requested_wqe16_case_passed=True,reused_verified_build=True,
        rootinfo=str(rootinfo),workspace=str(ROOT),attempt=str(attempt),artifact_sha256=artifacts,
        tokens_per_wqe=16,warmup=10,measured=50,cores_per_rank=48,traffic_mode='mixed',
        mesh_data_enabled=True,clos_payload_verified=True,mesh_payload_verified=True,
        active_jettys_per_rank=96,clos_shared_jettys_per_rank=48,mesh_jettys_per_peer=16,sender_cores_per_rank=48,
        system=summary['system'],per_rank=rank_means,per_rank_mean_only=True,payload_verified=True,worker_exit_checked=True,
        wqe_multiset_unchanged=True,per_queue_wqe_multiset_unchanged=True,serialized_plan_verified=True,
        wqe_multiset_comparison='within_wqe16_before_after_shuffle',grouping_changed_from8_to16=True,
        wqe_order='shuffle',mesh_wqe_order='shuffle',shuffle_seed=20261223,
        changed_clos_queue_count=changed[0],changed_mesh_queue_count=changed[1],
        device_kernel_unchanged=True,all_native_artifacts_identical_to_wqe8=True,record_coverage_identical_to_wqe8=True,
        wqes_per_round_all_ranks=3470,wqes_by_kind=dict(CLOS=2200,Mesh=1270),
        wqe_token_histogram_by_kind=dict(CLOS=dict(histogram[0]),Mesh=dict(histogram[1])),
        rank_mean_average_GBps={name:sum(r[name]['send_GBps']['mean'] for r in summary['per_rank'])/16 for name in ('CLOS','Mesh','total')},
        rounds_measured=list(range(10,60)),round_duration_us=rounds,
        slow_round_threshold_us=80,slow_rounds_over_80us=[r+10 for r,v in enumerate(rounds['total']) if v>80],
        previous_wqe8_system=previous['system'],previous_wqe8_rank_mean_average_GBps=previous['rank_mean_average_GBps'],
        summary=str(output/'summary.json'),max_poll_gap_us=max(x['max_poll_gap_us']['max'] for x in summary['per_jetty']))
    assert len(json.dumps(compact).encode())<24000
    (ROOT/'verified-wqe16-result.json').write_text(json.dumps(compact,indent=2))
    print(json.dumps(compact),flush=True)
if __name__=='__main__':main()
