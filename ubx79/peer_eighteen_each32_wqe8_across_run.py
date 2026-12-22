import json
import datetime
import pathlib
import shlex
import subprocess
import sys

STAGE = pathlib.Path(r'C:\Users\c00987234\AppData\Local\Temp\ubx79-74a12b6-nco1vi48')
SCRIPT = r'''
import collections,decimal,hashlib,json,os,pathlib,re,signal,socket,statistics,subprocess,sys,time
ROOT=pathlib.Path(__file__).resolve().parent
OLD=pathlib.Path('/root/ubx79-74a12b6-KT2oHFa3')
REVISION='4f90674f6202d1b1381bbba3c106c8ec950cc588'
MATRIX=ROOT/'eighteen-jetty-each32-wqe8-across-matrix'
PATHS={'same_zone_across_4p':[0,4,8,12]}
EXPECTED={576:{8:216}}

def process_info(pid):
    proc=pathlib.Path('/proc',str(pid))
    fields=proc.joinpath('stat').read_text().rsplit(')',1)[1].split()
    return {'pid':pid,'parent':int(fields[1]),'start':fields[19],
            'exe':os.readlink(proc/'exe'),'cwd':os.readlink(proc/'cwd'),
            'args':proc.joinpath('cmdline').read_bytes().decode(errors='replace').split(chr(0))}

def matching_signal(info,sig):
    try:
        if process_info(info['pid'])['start']==info['start']: os.kill(info['pid'],sig)
    except (FileNotFoundError,ProcessLookupError): pass

def occupying_processes(devices):
    found={}
    for device in devices:
        p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=12)
        assert p.returncode==0,'NPU query failed: '+str(device)
        pids=[int(v) for v in re.findall(r'Process id\s*:\s*(\d+)',p.stdout)]
        assert pids or 'No process in device' in p.stdout,'Unrecognized NPU occupancy'
        for pid in pids:
            assert pid>1 and pid!=os.getpid()
            try: found[pid]=process_info(pid)
            except (FileNotFoundError,ProcessLookupError): pass
    return found

def hccl_job_root(info):
    root=info
    if '/hccl_test/bin/' not in info['exe'] or not info['exe'].endswith('_test'): return root
    cursor=info
    for depth in range(6):
        if cursor['parent']<=1: break
        try: parent=process_info(cursor['parent'])
        except (FileNotFoundError,ProcessLookupError): break
        name=pathlib.Path(parent['exe']).name
        if name in ('hydra_pmi_proxy','mpiexec.hydra','timeout'):
            root=parent
        elif name in ('bash','sh'):
            # 仅终结明确运行 HCCL 的非交互命令；不触及交互 shell、SSH 或服务进程。
            inline=any(flag in parent['args'] for flag in ('-c','-lc','-ec','-lec'))
            command=' '.join(parent['args'][1:])
            if not (inline and parent['cwd']==info['cwd'] and 'hccl_test' in command and '_test' in command): break
            root=parent
        else: break
        cursor=parent
    return root

def ensure_idle(devices):
    terminated={}; roots_seen={}
    for attempt in range(3):
        found=occupying_processes(devices)
        if not found:
            print(json.dumps({'occupancy_checked':devices,'terminated':terminated,'terminated_hccl_job_roots':roots_seen}),flush=True)
            return
        roots={root['pid']:root for root in (hccl_job_root(info) for info in found.values())}
        tree=dict(found); tree.update(roots)
        snapshot={}
        for proc in pathlib.Path('/proc').iterdir():
            if not proc.name.isdigit(): continue
            try: snapshot[int(proc.name)]=process_info(int(proc.name))
            except (FileNotFoundError,ProcessLookupError,PermissionError): pass
        while True:
            children={pid:info for pid,info in snapshot.items() if info['parent'] in tree and pid not in tree}
            if not children: break
            tree.update(children)
        for pid,info in roots.items():
            roots_seen[pid]=info['exe']
            matching_signal(info,signal.SIGTERM)
        for pid,info in tree.items():
            assert pid>1 and pid!=os.getpid()
            matching_signal(info,signal.SIGTERM); terminated[pid]=info['exe']
        time.sleep(3)
        for info in tree.values(): matching_signal(info,signal.SIGKILL)
        time.sleep(2)
    remaining=occupying_processes(devices)
    assert not remaining,'NPU still occupied after bounded job cleanup: '+json.dumps({pid:info['exe'] for pid,info in remaining.items()})
    print(json.dumps({'occupancy_checked':devices,'terminated':terminated,'terminated_hccl_job_roots':roots_seen}),flush=True)

def choose_port(preferred):
    for base in [preferred]+list(range(30000,62000,160)):
        probes=[]
        try:
            for candidate in range(base,base+120):
                probe=socket.socket()
                probes.append(probe)
                probe.bind(('127.0.0.1',candidate))
        except OSError:
            continue
        else:
            return base
        finally:
            for probe in probes: probe.close()
    raise RuntimeError('No free test port block found')

def stats(values):
    return {'min':min(values),'mean':statistics.mean(values),'median':statistics.median(values),'max':max(values)}

def transfer_window(row):
    # 传输只统计最早门铃至最晚尾 CQE 观察，准备阶段及轮末屏障不计入。
    assert len(row['cores'])==len(row['doorbells'])==54
    assert all(begin<bell<end for (begin,end),bell in zip(row['cores'],row['doorbells']))
    assert row['drain_end']==max(end for begin,end in row['cores'])
    return min(row['doorbells']),row['drain_end']

def analyze(directory,path,tokens,group):
    from clock_results import correct
    devices=PATHS[path]
    summary=json.loads((directory/'summary.json').read_text())
    assert summary['passed'] and summary['warmup']==10 and summary['measured']==50
    assert summary['tokens_per_wqe']==group and summary['token_bytes']==4096
    assert summary['forwarders_per_rank']==54 and summary['wqes_per_rank']==EXPECTED[tokens][group]
    assert summary['qps_per_target']==18 and summary['allocated_qps_per_rank']==54 and summary['active_qps_per_rank']==54
    assert summary['active_qps_per_target']==[18,18,18] and summary['cores_per_target']==18
    assert tokens==576 and group==8 and summary['wqe_token_counts_per_core']==[[8,8,8,8]]*54
    assert sum(map(sum,summary['wqe_bytes_per_core']))==tokens*4096*3
    assert all(0 < size <= group*4096 and size%4096==0 for sizes in summary['wqe_bytes_per_core'] for size in sizes)
    rows=[]; models=[]; rank_results=[]
    for rank,device in enumerate(devices):
        samples=[json.loads(v) for v in (directory/('rank'+str(rank)+'.timings.jsonl')).read_text().splitlines()]
        assert len(samples)==60 and [v['round'] for v in samples]==list(range(60))
        assert all(v['tokens_per_wqe']==group and v['token_bytes']==4096 and len(v['cores'])==54 and len(v['doorbells'])==54 for v in samples)
        model=json.loads((directory/('rank'+str(rank)+'.timings.jsonl.clock.json')).read_text())
        assert model['state']==2 and model['rank']==rank and model['frequency']==1000000000
        rows.append(samples); models.append(model)
        local_windows=[transfer_window(v) for v in samples]
        durations=[(end-start)/1000 for start,end in local_windows[10:]]
        rank_results.append({'rank':rank,'device':device,'bytes_per_round':tokens*4096*3,'doorbell_to_poll_us':stats(durations),'send_GBps':stats([tokens*4096*3/(v*1000) for v in durations])})
    windows=[]; skews=[]
    with decimal.localcontext() as context:
        context.prec=40
        for round_id in range(10,60):
            assert len({v[round_id]['clock_target'] for v in rows})==1
            starts=[correct(model,decimal.Decimal(transfer_window(v[round_id])[0])) for model,v in zip(models,rows)]
            ends=[correct(model,decimal.Decimal(v[round_id]['drain_end'])) for model,v in zip(models,rows)]
            windows.append(float(max(ends)-min(starts))/1000)
            skews.append(float(max(starts)-min(starts))/1000)
    histogram=collections.Counter(count for counts in summary['wqe_token_counts_per_core'] for count in counts)
    result={'revision':REVISION,'metric':'doorbell_to_tail_cqe_poll','rank_window':'min doorbell to max tail CQE within rank','system_window':'calibrated min doorbell to max tail CQE across ranks','rank_mean_average_GBps':statistics.mean(value['send_GBps']['mean'] for value in rank_results),'path':path,'tokens_per_peer':tokens,'tokens_per_wqe':group,'tokens_per_jetty':32,'wqes_per_jetty':4,'token_bytes':4096,'warmup':10,'measured':50,'total_send_bytes':tokens*4096*12,'system_send_GBps':stats([tokens*4096*12/(v*1000) for v in windows]),'system_duration_us':stats(windows),'start_skew_us':stats(skews),'per_rank':rank_results,'wqes_per_rank':summary['wqes_per_rank'],'wqe_token_histogram_per_rank':dict(histogram),'full_wqes_per_rank':histogram[group],'tail_wqes_per_rank':sum(count for size,count in histogram.items() if size<group),'payload_verified':True,'worker_exit_checked':True,'jettys_created_per_rank':54,'jettys_active_per_rank':54,'cores_per_target':18,'forwarders_per_rank':54,'directory':str(directory)}
    (directory/'common-window-summary.json').write_text(json.dumps(result,indent=2))
    return result

def load_result(case):
    path=case/'result.json'
    if not path.is_file(): return None
    value=json.loads(path.read_text())
    assert value['metric']=='doorbell_to_tail_cqe_poll' and value['revision']==REVISION and value['payload_verified'] and value['worker_exit_checked'] and value['jettys_created_per_rank']==54 and value['forwarders_per_rank']==54 and value['tokens_per_jetty']==32 and value['wqes_per_jetty']==4
    return value

def main():
    assert json.loads((ROOT/'deployment.json').read_text())['revision']==REVISION
    for name,digest in json.loads((ROOT/'build-artifacts.json').read_text()).items():
        assert hashlib.sha256((ROOT/'build'/name).read_bytes()).hexdigest()==digest
    fresh=json.loads((OLD/'fresh-rootinfo-latest.json').read_text()); assert fresh['hardware_verified']
    rootinfo=pathlib.Path(fresh['rootinfo'])
    assert hashlib.sha256(rootinfo.read_bytes()).hexdigest()=='3bc281512f4742dd4b20e8e8d1214650058e180251bcf65de1552f6268f2e5b5'
    hccp=pathlib.Path('/root/selfgz182118911890/run_package/hcomm/x86_64-linux/lib64/libra.so')
    assert hashlib.sha256(hccp.read_bytes()).hexdigest()=='2dfe7a5d97efab98a38ce666c94bcc3f6a4f474d58cf14a4b342981523ee28e0'
    MATRIX.mkdir(exist_ok=True)
    phase_state=MATRIX/'phase-state.json'
    phase_state.write_text(json.dumps({'pid':os.getpid(),'state':'RUNNING','started':time.time()}))
    # 已确认旧主控和 worker 消失时，仅终结旧 receipt 的 RUNNING 标记，保留原始失败目录。
    current=MATRIX/'current-attempt.json'
    if current.is_file():
        old_attempt=pathlib.Path(json.loads(current.read_text())['attempt'])/'receipt.json'
        if old_attempt.is_file():
            value=json.loads(old_attempt.read_text())
            if value['state']=='RUNNING' and not pathlib.Path('/proc',str(value.get('pid',0))).exists():
                value.update(state='INTERRUPTED',termination_source='unknown; previous controller no longer exists')
                old_attempt.write_text(json.dumps(value,indent=2))
    release=ROOT/'source/dispatch/dispatch-release'
    sys.path.insert(0,str(release/'tests/hardware'))
    # 校准完成后、真正启动 worker 前再检查占用，避免其他任务在校准期间抢占卡。
    launcher=ROOT/'launch_peer_eighteen_each32_wqe8_across_case.py'
    launcher.write_text("import sys\nfrom peer_eighteen_each32_wqe8_across_run import ensure_idle\nsys.path.insert(0,"+repr(str(release/'tests/hardware'))+")\nimport run_ep16_first_hop as m\noriginal=m.run_case\ndef guarded(args,output,path,devices,tokens,port,clock_models):\n ensure_idle(devices)\n return original(args,output,path,devices,tokens,port,clock_models)\nm.run_case=guarded\nm.main()\n")
    selected=None
    for path in PATHS:
        if any(load_result(MATRIX/path/('wqe'+str(group))/('tokens'+str(tokens))) is None for group in [8] for tokens in [576]):
            selected=path; break
    if selected is None:
        print(json.dumps({'case_already_passed':True,'matrix':str(MATRIX)})); return
    env_output=subprocess.run(['bash','-c','source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null && env -0'],capture_output=True,timeout=20)
    assert env_output.returncode==0
    env=dict(v.split('=',1) for v in env_output.stdout.decode().split(chr(0)) if '=' in v)
    env={k:v for k,v in env.items() if not k.startswith('TILEXR_') and k not in ['ASCEND_VISIBLE_DEVICES','ASCEND_RT_VISIBLE_DEVICES']}
    env['LD_LIBRARY_PATH']=':'.join([str(OLD/'urma-install/lib'),str(hccp.parent),env.get('LD_LIBRARY_PATH','')])
    env['TILEXR_UDMA_ROOTINFO_PATH']=str(rootinfo)
    env['UBX_EP16_URMA_QP_ROUTE']='topology' if selected=='within_4p' else 'port_count:4'
    # 仅为本次子进程保留 ERROR 日志；正常路径无逐轮调试输出，设备计时边界不变。
    runtime_logs=MATRIX/'runtime-logs'; runtime_logs.mkdir(exist_ok=True)
    env.update(ASCEND_SLOG_PRINT_TO_STDOUT='1',ASCEND_GLOBAL_LOG_LEVEL='3',ASCEND_PROCESS_LOG_PATH=str(runtime_logs))
    phase_start=time.monotonic()
    new_cases=0
    print(json.dumps({'phase':selected,'revision':REVISION,'matrix':str(MATRIX),'rootinfo':str(rootinfo)}),flush=True)
    for index,(group,tokens) in enumerate((g,t) for g in [8] for t in [576]):
        case=MATRIX/selected/('wqe'+str(group))/('tokens'+str(tokens))
        if load_result(case) is not None: continue
        assert time.monotonic()-phase_start<780,'Phase budget exhausted; resume only unfinished cases'
        ensure_idle(PATHS[selected])
        case.mkdir(parents=True,exist_ok=True)
        attempt=case/('attempt-'+time.strftime('%Y%m%dT%H%M%S'))
        attempt.mkdir()
        output=attempt/'output'
        preferred=(16000 if selected=='within_4p' else 22000)+index*400
        port=choose_port(preferred)
        print(json.dumps({'test_port':port,'preferred_port':preferred,'port_block_size':120}),flush=True)
        command=[sys.executable,str(launcher),'--build',str(ROOT/'build'),'--output',str(output),'--exchange','--forwarders','54','--urma','--clock-install',str(OLD/'clock-install'),'--path',selected,'--tokens',str(tokens),'--tokens-per-wqe',str(group),'--token-bytes','4096','--warmup','10','--measured','50','--port',str(port)]
        receipt={'revision':REVISION,'path':selected,'tokens_per_peer':tokens,'tokens_per_wqe':group,'state':'RUNNING','attempt':str(attempt)}
        receipt_path=attempt/'receipt.json'; receipt_path.write_text(json.dumps(receipt,indent=2))
        (MATRIX/'current-attempt.json').write_text(json.dumps(receipt))
        log=attempt/'controller.log'
        with log.open('wb') as stream:
            process=subprocess.Popen(command,env=env,stdout=stream,stderr=subprocess.STDOUT,start_new_session=True)
            receipt['pid']=process.pid; receipt_path.write_text(json.dumps(receipt,indent=2))
            started=time.monotonic()
            while True:
                try:
                    code=process.wait(timeout=5); break
                except subprocess.TimeoutExpired:
                    # 持续输出保持 SSH 数据流活跃，记录当前子进程而不改变测试轮次。
                    heartbeat={'heartbeat':True,'path':selected,'tokens_per_peer':tokens,'tokens_per_wqe':group,'controller_pid':process.pid,'phase_pid':os.getpid(),'elapsed_s':round(time.monotonic()-started,1)}
                    phase_state.write_text(json.dumps(heartbeat|{'state':'RUNNING','time':time.time()}))
                    print(json.dumps(heartbeat),flush=True)
                    if time.monotonic()-started<180: continue
                    os.killpg(process.pid,signal.SIGTERM)
                    try: process.wait(timeout=10)
                    except subprocess.TimeoutExpired: os.killpg(process.pid,signal.SIGKILL); process.wait()
                    code=124; break
        receipt.update(state='EXITED',exit_code=code); receipt_path.write_text(json.dumps(receipt,indent=2))
        if code:
            print(json.dumps({'failed_case':receipt}),flush=True)
            sys.stderr.write('Controller failure: '+'\n'.join(log.read_text(errors='replace').splitlines()[-5:])[-800:])
            base=output if group==1 else output/('wqe'+str(group))
            for f in sorted((base/selected/('tokens'+str(tokens))).glob('rank*.log')):
                sys.stderr.write('\n'+f.name+': '+'\n'.join(f.read_text(errors='replace').splitlines()[-3:])[-350:])
            for f in sorted(attempt.rglob('local*.log')):
                lines=f.read_text(errors='replace').splitlines()
                if not any('[ERROR]' in v or '507033' in v for v in lines): continue
                errors=[v for v in lines if '[ERROR]' in v or '507033' in v]
                sys.stderr.write('\n'+f.name+': '+'\n'.join(errors[:4])[-1500:])
            raise SystemExit(code)
        base=output if group==1 else output/('wqe'+str(group))
        result=analyze(base/selected/('tokens'+str(tokens)),selected,tokens,group)
        (case/'result.json').write_text(json.dumps(result,indent=2))
        print(json.dumps(result),flush=True)
        # 共享服务器曾中断长 SSH 批次；每次只完成一个新档位，下一请求从断点继续。
        new_cases+=1
        break
    results=[load_result(MATRIX/path/('wqe'+str(group))/('tokens'+str(tokens))) for path in PATHS for group in [8] for tokens in [576]]
    passed=[v for v in results if v is not None]
    (MATRIX/'verified-results.json').write_text(json.dumps(passed,indent=2))
    assert new_cases==1,'This execution must complete exactly one pending case'
    phase_count=len([v for v in passed if v['path']==selected])
    phase_state.write_text(json.dumps({'pid':os.getpid(),'state':'EXITED','exit_code':0,'phase':selected,'time':time.time()}))
    print(json.dumps({'phase':selected,'phase_passed':phase_count==1,'phase_completed_cases':phase_count,'cases_completed_this_execution':new_cases,'passed_cases':len(passed),'expected_total':1,'result_file':str(MATRIX/'verified-results.json')}),flush=True)

if __name__=='__main__': main()
'''


def main():
    state = json.loads((STAGE / 'peer-eighteen-deploy-state.json').read_text())
    remote = state['remote']
    (STAGE / 'peer_eighteen_each32_wqe8_across_run.py').write_bytes(SCRIPT.encode())
    p = subprocess.run(['scp', '-q', '-o', 'BatchMode=yes', 'peer_eighteen_each32_wqe8_across_run.py',
                        'root@90.90.93.79:' + remote + '/'], cwd=STAGE,
                       capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, p.stderr[-1000:]
    p = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                        '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=6',
                        'root@90.90.93.79', 'python3 -u ' + shlex.quote(remote + '/peer_eighteen_each32_wqe8_across_run.py')],
                       capture_output=True, text=True, timeout=920)
    stamp = datetime.datetime.now().strftime('%Y%m%dT%H%M%S')
    (STAGE / ('peer-four-run-' + stamp + '.log')).write_text(p.stdout + p.stderr, encoding='utf-8')
    (STAGE / 'peer-four-run-output.log').write_text(p.stdout + p.stderr, encoding='utf-8')
    # 完整单卡统计保留在绿区结果文件；跨区仅返回矩阵统计，限制 envelope 转义后的体积。
    lines = []
    for line in p.stdout.splitlines():
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict) and value.get('heartbeat'):
            continue
        if isinstance(value, dict) and 'tokens_per_wqe' in value and 'system_send_GBps' in value:
            value = {key: item for key, item in value.items() if key not in ('per_rank', 'directory')}
        lines.append(json.dumps(value))
    compact = '\n'.join(lines)
    assert len(compact.encode()) < 24000, 'Use saved-evidence summary; output exceeds return budget'
    print(compact)
    if p.returncode:
        sys.stderr.write(p.stderr[-2400:])
    raise SystemExit(p.returncode)


if __name__ == '__main__':
    main()
