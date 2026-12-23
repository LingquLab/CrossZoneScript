
import collections,decimal,hashlib,json,os,pathlib,re,signal,socket,statistics,subprocess,sys,time
ROOT=pathlib.Path(__file__).resolve().parent
OLD=pathlib.Path('/root/ubx79-74a12b6-KT2oHFa3')
REVISION='6551c92e40c857e4a1a4d7de9c6320902665d302'
SHARED=True
FORWARDERS=48
MATRIX=ROOT/'shared-jetty48-abcabc-wqe8-across-matrix'
PATHS={'same_zone_across_4p':[0,4,8,12]}
EXPECTED={768:{8:288}}

def ensure_idle(devices):
    # 仅使用空闲卡，避免其他任务干扰对照；本任务的超时进程由独立进程组收回。
    for i in range(6):
        busy=[]
        for device in devices:
            p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=10)
            assert p.returncode==0, 'Device query failed'
            if 'No process in device' not in p.stdout: busy.append(device)
        if not busy:
            print(json.dumps({'idle':devices}),flush=True)
            return
        if i<5: time.sleep(6)
    raise RuntimeError('NPU busy: '+str(busy))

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
    assert len(row['cores'])==len(row['doorbells'])==FORWARDERS
    assert all(begin<bell<end for (begin,end),bell in zip(row['cores'],row['doorbells']))
    assert row['drain_end']==max(end for begin,end in row['cores'])
    return min(row['doorbells']),row['drain_end']

def analyze(directory,path,tokens,group):
    from clock_results import correct
    devices=PATHS[path]
    summary=json.loads((directory/'summary.json').read_text())
    assert summary['passed'] and summary['warmup']==10 and summary['measured']==50
    assert summary['tokens_per_wqe']==group and summary['token_bytes']==4096
    assert summary['forwarders_per_rank']==FORWARDERS and summary['wqes_per_rank']==EXPECTED[tokens][group]
    assert summary['qps_per_target']==48 and summary['allocated_qps_per_rank']==FORWARDERS and summary['active_qps_per_rank']==FORWARDERS
    assert summary['active_qps_per_target']==[48,48,48] and summary['cores_per_target']==48
    assert tokens==768 and group==8 and summary['wqe_token_counts_per_core']==[[8]*6]*48
    assert summary['shared_jetty']==SHARED and summary['targets_per_jetty']==(3 if SHARED else 1)
    assert sum(map(sum,summary['wqe_bytes_per_core']))==tokens*4096*3
    assert all(0 < size <= group*4096 and size%4096==0 for sizes in summary['wqe_bytes_per_core'] for size in sizes)
    assert summary['interleave_targets'] and summary['cqes_per_qp_per_round']==1
    assert summary['clock_aligned'] and summary['round_end_barrier']
    trace=json.loads((directory/'first-hop.last.trace.json').read_text())
    recorded=set()
    for event in trace['traceEvents']:
        if event.get('name')!='Doorbell to last CQE': continue
        rank=devices.index(event['pid'])
        expected=[devices[(rank+i)%4] for i in (1,2,3)]*2
        assert event['args']['wqe_target_devices']==expected
        assert event['args']['wqe_bytes']==[32768]*6
        recorded.add((rank,event['tid']))
    assert recorded=={(r,c) for r in range(4) for c in range(48)}
    rows=[]; models=[]; rank_results=[]
    for rank,device in enumerate(devices):
        samples=[json.loads(v) for v in (directory/('rank'+str(rank)+'.timings.jsonl')).read_text().splitlines()]
        assert len(samples)==60 and [v['round'] for v in samples]==list(range(60))
        assert all(v['tokens_per_wqe']==group and v['token_bytes']==4096 and len(v['cores'])==FORWARDERS and len(v['doorbells'])==FORWARDERS for v in samples)
        model=json.loads((directory/('rank'+str(rank)+'.timings.jsonl.clock.json')).read_text())
        assert model['state']==2 and model['rank']==rank and model['frequency']==1000000000
        rows.append(samples); models.append(model)
        assert all(v['interleave_targets'] and bool(v.get('shared_jetty',False))==SHARED for v in samples)
        local_windows=[transfer_window(v) for v in samples]
        durations=[(end-start)/1000 for start,end in local_windows[10:]]
        rank_results.append({'rank':rank,'device':device,'bytes_per_round':tokens*4096*3,'doorbell_to_poll_us':stats(durations),'send_GBps':stats([tokens*4096*3/(v*1000) for v in durations])})
    windows=[]; skews=[]; spreads=[]; ratios=[]; db_spans=[]
    with decimal.localcontext() as context:
        context.prec=40
        for round_id in range(10,60):
            assert len({v[round_id]['clock_target'] for v in rows})==1
            starts=[correct(model,decimal.Decimal(transfer_window(v[round_id])[0])) for model,v in zip(models,rows)]
            ends=[correct(model,decimal.Decimal(v[round_id]['drain_end'])) for model,v in zip(models,rows)]
            # 用同一组时钟模型校准四卡 192 个核的尾 CQE 和门铃。
            first_cqe=min(correct(m,decimal.Decimal(min(end for _,end in v[round_id]['cores']))) for m,v in zip(models,rows))
            last_db=max(correct(m,decimal.Decimal(max(v[round_id]['doorbells']))) for m,v in zip(models,rows))
            spread=max(ends)-first_cqe
            spreads.append(float(spread)/1000)
            ratios.append(float(spread/(max(ends)-min(starts))))
            db_spans.append(float(last_db-min(starts))/1000)
            windows.append(float(max(ends)-min(starts))/1000)
            skews.append(float(max(starts)-min(starts))/1000)
    histogram=collections.Counter(count for counts in summary['wqe_token_counts_per_core'] for count in counts)
    result={'revision':REVISION,'metric':'doorbell_to_tail_cqe_poll','rank_window':'min doorbell to max tail CQE within rank','system_window':'calibrated min doorbell to max tail CQE across ranks','rank_mean_average_GBps':statistics.mean(value['send_GBps']['mean'] for value in rank_results),'path':path,'tokens_per_peer':tokens,'tokens_per_wqe':group,'tokens_per_jetty':48 if SHARED else 16,'tokens_per_jetty_per_peer':16,'wqes_per_jetty':6 if SHARED else 2,'shared_jetty':SHARED,'targets_per_jetty':3 if SHARED else 1,'queue_alias_verified':SHARED,'token_bytes':4096,'warmup':10,'measured':50,'total_send_bytes':tokens*4096*12,'system_send_GBps':stats([tokens*4096*12/(v*1000) for v in windows]),'system_duration_us':stats(windows),'start_skew_us':stats(skews),'per_rank':rank_results,'wqes_per_rank':summary['wqes_per_rank'],'wqe_token_histogram_per_rank':dict(histogram),'full_wqes_per_rank':histogram[group],'tail_wqes_per_rank':sum(count for size,count in histogram.items() if size<group),'payload_verified':True,'worker_exit_checked':True,'jettys_created_per_rank':FORWARDERS,'jettys_active_per_rank':FORWARDERS,'cores_per_target':48,'forwarders_per_rank':FORWARDERS,'directory':str(directory)}
    result.update(sq_order='ABCABC',cqe_spread_us=stats(spreads),cqe_spread_ratio=stats(ratios),all_core_doorbell_spread_us=stats(db_spans))
    (directory/'common-window-summary.json').write_text(json.dumps(result,indent=2))
    return result

def load_result(case):
    path=case/'result.json'
    if not path.is_file(): return None
    value=json.loads(path.read_text())
    assert value['metric']=='doorbell_to_tail_cqe_poll' and value['revision']==REVISION and value['payload_verified'] and value['worker_exit_checked'] and value['jettys_created_per_rank']==FORWARDERS and value['forwarders_per_rank']==FORWARDERS and value['tokens_per_jetty']==(48 if SHARED else 16) and value['wqes_per_jetty']==(6 if SHARED else 2) and value['shared_jetty']==SHARED
    return value

def main():
    assert json.loads((ROOT/'deployment.json').read_text())['revision']==REVISION
    expected_artifacts=json.loads((ROOT/'build-artifacts.json').read_text())
    assert expected_artifacts=={'ubx_ep16_first_hop': '609bc2102ca1efe8d5285aa8338d1f3703d87a38db9f5ad29507a3d58713030d', 'ubx_ep16_first_hop.o': 'f497681c2a14d6cbe075984533e6d989e0bf6c2a4efa9c32946b70e117109d2b', 'ubx_clock_calibrate': '38c735e148b3b2cef9158c1ec130e9998443c3ca695ce2d6a4a3dbe30259c5c0', 'ubx_clock_wait.o': 'de7958029d60086751be0197f18931f05456ce7b6e34a3ae0caec2d24de283b8'}
    for name,digest in expected_artifacts.items():
        assert hashlib.sha256((ROOT/'build'/name).read_bytes()).hexdigest()==digest
    fresh=json.loads((OLD/'fresh-rootinfo-latest.json').read_text()); assert fresh['hardware_verified']
    rootinfo=pathlib.Path(fresh['rootinfo'])
    assert hashlib.sha256(rootinfo.read_bytes()).hexdigest()=='3bc281512f4742dd4b20e8e8d1214650058e180251bcf65de1552f6268f2e5b5'
    hccp=pathlib.Path('/root/selfgz182118911890/run_package/hcomm/x86_64-linux/lib64/libra.so')
    assert hashlib.sha256(hccp.read_bytes()).hexdigest()=='2dfe7a5d97efab98a38ce666c94bcc3f6a4f474d58cf14a4b342981523ee28e0'
    runtime=json.loads((ROOT/'private-runtime.json').read_text())
    assert runtime['sha256']=='b4cbfd2d1566d57c510f9c9ce1f5f511cb51490ed54bf15480e58c3fbbd8cb41'
    assert hashlib.sha256(pathlib.Path(runtime['library']).read_bytes()).hexdigest()==runtime['sha256']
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
    launcher=ROOT/'launch_shared_jetty48_abcabc_wqe8_case.py'
    launcher.write_text("import sys\nfrom shared_jetty48_abcabc_wqe8_server import ensure_idle\nsys.path.insert(0,"+repr(str(release/'tests/hardware'))+")\nimport run_ep16_first_hop as m\noriginal=m.run_case\ndef guarded(args,output,path,devices,tokens,port,clock_models):\n ensure_idle(devices)\n return original(args,output,path,devices,tokens,port,clock_models)\nm.run_case=guarded\nm.main()\n")
    selected=None
    for path in PATHS:
        if any(load_result(MATRIX/path/('wqe'+str(group))/('tokens'+str(tokens))) is None for group in [8] for tokens in [768]):
            selected=path; break
    if selected is None:
        print(json.dumps({'case_already_passed':True,'matrix':str(MATRIX)})); return
    env_output=subprocess.run(['bash','-c','source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null && env -0'],capture_output=True,timeout=20)
    assert env_output.returncode==0
    env=dict(v.split('=',1) for v in env_output.stdout.decode().split(chr(0)) if '=' in v)
    env={k:v for k,v in env.items() if not k.startswith('TILEXR_') and k not in ['ASCEND_VISIBLE_DEVICES','ASCEND_RT_VISIBLE_DEVICES']}
    env['LD_LIBRARY_PATH']=':'.join([str(pathlib.Path(runtime['library']).parent),str(hccp.parent),env.get('LD_LIBRARY_PATH','')])
    env['TILEXR_UDMA_ROOTINFO_PATH']=str(rootinfo)
    env['UBX_EP16_URMA_QP_ROUTE']='topology' if selected=='within_4p' else 'port_count:4'
    # 仅为本次子进程保留 ERROR 日志；正常路径无逐轮调试输出，设备计时边界不变。
    runtime_logs=MATRIX/'runtime-logs'; runtime_logs.mkdir(exist_ok=True)
    env.update(ASCEND_SLOG_PRINT_TO_STDOUT='1',ASCEND_GLOBAL_LOG_LEVEL='3',ASCEND_PROCESS_LOG_PATH=str(runtime_logs))
    phase_start=time.monotonic()
    new_cases=0
    print(json.dumps({'phase':selected,'revision':REVISION,'matrix':str(MATRIX),'rootinfo':str(rootinfo)}),flush=True)
    for index,(group,tokens) in enumerate((g,t) for g in [8] for t in [768]):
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
        command=[sys.executable,str(launcher),'--build',str(ROOT/'build'),'--output',str(output),'--exchange','--forwarders',str(FORWARDERS),'--urma','--shared-jetty','--interleave-targets','--clock-install',str(OLD/'clock-install'),'--path',selected,'--tokens',str(tokens),'--tokens-per-wqe',str(group),'--token-bytes','4096','--warmup','10','--measured','50','--port',str(port)]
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
    results=[load_result(MATRIX/path/('wqe'+str(group))/('tokens'+str(tokens))) for path in PATHS for group in [8] for tokens in [768]]
    passed=[v for v in results if v is not None]
    (MATRIX/'verified-results.json').write_text(json.dumps(passed,indent=2))
    assert new_cases==1,'This execution must complete exactly one pending case'
    phase_count=len([v for v in passed if v['path']==selected])
    phase_state.write_text(json.dumps({'pid':os.getpid(),'state':'EXITED','exit_code':0,'phase':selected,'time':time.time()}))
    print(json.dumps({'phase':selected,'phase_passed':phase_count==1,'phase_completed_cases':phase_count,'cases_completed_this_execution':new_cases,'passed_cases':len(passed),'expected_total':1,'result_file':str(MATRIX/'verified-results.json')}),flush=True)

if __name__=='__main__': main()
