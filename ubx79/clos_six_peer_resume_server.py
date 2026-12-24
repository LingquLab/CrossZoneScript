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
REVISION='7f3c565e14864e574339984ecb9e44b3e2208318'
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
    # 先检查现有尝试和活跃进程，已完成样本复核后复用，运行中或不确定状态停止续测。
    active=[]
    targets={str(ROOT/'build/ubx_ep16_mixed'),str(ROOT/'source/dispatch/stage1/tests/hardware/run_mixed.py'),str(ROOT/'clos_six_peer_server.py')}
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit() or int(proc.name)==os.getpid():continue
        try:argv=proc.joinpath('cmdline').read_bytes().decode(errors='replace').split(chr(0))
        except OSError:continue
        if targets.intersection(argv):active.append(int(proc.name))
    attempts={}
    for n in (5,6):
        previous=list(ROOT.glob('six-peer-'+str(n)+'-attempt-*'))
        assert len(previous)<=1,'Multiple attempts require diagnosis'
        if previous:
            receipt=json.loads((previous[0]/'receipt.json').read_text())
            assert receipt['revision']==REVISION and receipt['case_peers']==n
            assert receipt['state']=='EXITED' and receipt['exit_code']==0,'Unfinished/failed attempt cannot be replayed'
            assert (previous[0]/'output/summary.json').exists(),'Successful receipt has no summary'
            attempts[n]=previous[0]
    print(json.dumps(dict(resume_preflight=True,existing_cases=sorted(attempts),active_task_processes=active,
                         build_status=json.loads((ROOT/'build-status.json').read_text()))),flush=True)
    assert not active,'Previous task processes remain active'
    assert json.loads((ROOT/'build-status.json').read_text())=={'configure':0,'compile':0}
    artifacts=json.loads((ROOT/'build-artifacts.json').read_text())
    for n,h in artifacts.items():assert hashlib.sha256((ROOT/'build'/n).read_bytes()).hexdigest()==h
    for n,h in deployment['files'].items():assert hashlib.sha256((ROOT/'source'/n).read_bytes()).hexdigest()==h
    assert artifacts['ubx_ep16_mixed']=='e2963eda12a0794aa4134f72cbb8402993f9016b0829343ad4ed9c8b54e7e4c1'
    assert artifacts['ubx_ep16_mixed.o']=='7bd202ddbd199c8fd35ed896839292d94463ff26c7b9c1a1d4549c72ef87456d'
    release=ROOT/'source/dispatch/stage1'
    sys.path.insert(0,str(release/'tests/hardware'))
    from mixed_layout import compile_layout,write_plan
    from tempfile import TemporaryDirectory
    from collections import Counter
    cases={5:release/'fixtures/ep16-bs512-seed20261109.json',6:release/'fixtures/ep16-bs512-six-clos-seed20261109.json'}
    plan_hashes={};expected={};hists={};peers={}
    for count,case in cases.items():
        plans=compile_layout(case,8,48,'shuffle',20261223)
        amount=sum(p['send_stride'][0] for p in plans)
        assert amount=={5:142389248,6:155934720}[count]
        plan_hashes[count]={};hists[count]=Counter();peers[count]=[]
        with TemporaryDirectory(dir=str(ROOT)) as tmp:
            for r,p in enumerate(plans):
                f=Path(tmp)/str(r);write_plan(p,f,60);plan_hashes[count][r]=hashlib.sha256(f.read_bytes()).hexdigest()
                ds={op['peer'] for q in p['queues'] if q['kind']==0 for op in q['ops']}
                assert len(ds)==count;peers[count].append(sorted(ds))
                hists[count].update(op['bytes']//4096 for q in p['queues'] if q['kind']==0 for op in q['ops'])
        expected[count]=[p['send_stride'][0] for p in plans]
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
    cases_out=[]
    for count,case in cases.items():
        if count in attempts:
            attempt=attempts[count];output=attempt/'output'
        else:
            busy=occupiers()
            details=[]
            for pid in sorted({p for ps in busy.values() for p in ps}):
                proc=Path('/proc')/str(pid)
                try:details.append(dict(pid=pid,exe=str(proc.joinpath('exe').readlink()),cwd=str(proc.joinpath('cwd').readlink())))
                except OSError:pass
            print(json.dumps(dict(before_case=count,occupiers=busy,processes=details[:20])),flush=True)
            stop_restarting_test_launchers();cleanup_occupiers()
            attempt=ROOT/('six-peer-'+str(count)+'-attempt-'+datetime.datetime.now().strftime('%Y%m%dT%H%M%S'));attempt.mkdir()
            output=attempt/'output';env['ASCEND_PROCESS_LOG_PATH']=str(attempt/'runtime-logs')
            cmd=[sys.executable,str(release/'tests/hardware/run_mixed.py'),'--build',str(ROOT/'build'),
                 '--output',str(output),'--case',str(case),'--clock-install',str(OLD/'clock-install'),
                 '--port',str(free_port()),'--tokens-per-wqe','8','--warmup','10','--measured','50',
                 '--clos-only','--clos-jettys','48','--wqe-order','shuffle','--shuffle-seed','20261223']
            receipt=dict(revision=REVISION,attempt=str(attempt),case_peers=count,state='RUNNING')
            rf=attempt/'receipt.json';rf.write_text(json.dumps(receipt))
            with (attempt/'controller.log').open('wb') as stream:
                proc=subprocess.Popen(cmd,env=env,stdout=stream,stderr=subprocess.STDOUT,start_new_session=True)
                receipt['pid']=proc.pid;rf.write_text(json.dumps(receipt))
                try:code=proc.wait(timeout=570)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid,signal.SIGTERM)
                    try:proc.wait(timeout=8)
                    except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait()
                    code=124
            receipt.update(state='EXITED',exit_code=code);rf.write_text(json.dumps(receipt))
            if code:
                print(json.dumps(dict(failed=receipt,controller_tail=(attempt/'controller.log').read_text(errors='replace').splitlines()[-9:])),flush=True)
                raise SystemExit(code)
        summary=json.loads((output/'summary.json').read_text())
        assert summary['payload_verified'] and summary['worker_exit_checked'] and summary['mesh_quiet_verified']
        assert summary['active_jettys_per_rank']==48 and len(summary['per_jetty'])==768
        assert summary['tokens_per_wqe']==8 and summary['wqe_order']=='shuffle' and summary['shuffle_seed']==20261223
        assert summary['system']['CLOS']['bytes']==sum(expected[count]) and summary['system']['Mesh']['bytes']==0
        ranks=[]
        for r in summary['per_rank']:
            ri=r['rank'];v=r['CLOS'];assert v['bytes']==expected[count][ri]
            assert hashlib.sha256((output/f'rank{ri}.plan').read_bytes()).hexdigest()==plan_hashes[count][ri]
            log=(output/f'rank{ri}.log').read_text(errors='replace')
            assert f'MIXED_VERIFIED rank={ri} queues=96 active_queues=48 clos_jettys=48 mesh_quiet_verified=1 rounds=60' in log
            ranks.append(dict(rank=ri,bytes=v['bytes'],duration_us_mean=v['duration_us']['mean'],send_GBps_mean=v['send_GBps']['mean']))
        rounds,st=round_windows(output,48)
        for k in ('min','mean','median','max'):assert abs(st[k]-summary['system']['CLOS']['duration_us'][k])<1e-6
        item=dict(clos_peers=count,case_sha256=hashlib.sha256(case.read_bytes()).hexdigest(),summary=str(output/'summary.json'),
            system=summary['system']['CLOS'],per_rank=ranks,rank_mean_average_GBps=sum(r['send_GBps_mean'] for r in ranks)/16,
            wqes=sum(hists[count].values()),wqe_token_histogram=dict(hists[count]),peer_lists=peers[count],round_system_us=rounds,
            slow_rounds_over_80us=[r+10 for r,v in enumerate(rounds) if v>80],max_poll_gap_us=max(v['max_poll_gap_us']['max'] for v in summary['per_jetty']))
        cases_out.append(item);(attempt/'verified-case.json').write_text(json.dumps(item,indent=2))
    out=dict(requested_case_passed=True,revision=REVISION,workspace=str(ROOT),artifact_sha256=artifacts,cases=cases_out,
             tokens_per_wqe=8,clos_shared_jettys_per_rank=48,cores_per_rank=48,warmup=10,measured=50,traffic_mode='clos_only',
             wqe_order='shuffle',shuffle_seed=20261223,full_mirror_first_hop=True,payload_verified=True,worker_exit_checked=True,
             mesh_quiet_verified=True,metric='doorbell_to_observed_tail_cqe',experiment='prefilled_matrix_no_relay_dependency')
    assert len(json.dumps(out).encode())<24000
    (ROOT/'verified-six-peer-result.json').write_text(json.dumps(out,indent=2));print(json.dumps(out),flush=True)
if __name__=='__main__':main()
