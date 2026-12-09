"""一个10分钟窗口的前台监控；返回后由蓝区续窗，不脱离Bridge。"""
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
import argparse
import datetime
import json
import logging
from pathlib import Path
import shlex
import signal
import sys
import threading
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'megamoe_pr22'))
from common import HOSTS,connect
from checkpoint import write_state


def china_now():
    return datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).isoformat()


def main():
    parser=argparse.ArgumentParser(description='查询八机64卡NPU进程；只读采样，初始化已有进程不计为新启动')
    parser.add_argument('--args-file',type=Path,help='Bridge参数JSON；对应下列三个显式参数')
    parser.add_argument('--window-index',type=int,help='连续窗口编号，从1开始；必须显式提供')
    parser.add_argument('--window-seconds',type=int,default=600,help='汇报窗口秒数，默认600')
    parser.add_argument('--sample-interval-seconds',type=int,default=5,help='每卡采样间隔秒数，默认5；短进程可能漏记')
    parsed=parser.parse_args()
    if parsed.args_file:
        args=json.loads(parsed.args_file.read_text(encoding='utf-8'))
    else:
        if parsed.window_index is None:parser.error('必须提供 --window-index 或 --args-file')
        args=dict(window_index=parsed.window_index,window_seconds=parsed.window_seconds,sample_interval_seconds=parsed.sample_interval_seconds)
    assert set(args)=={'window_index','window_seconds','sample_interval_seconds'}
    index=args['window_index'];duration=args['window_seconds'];interval=args['sample_interval_seconds']
    assert type(index) is int and index>=1
    assert type(duration) is int and 5<=duration<=600
    assert type(interval) is int and 1<=interval<=10
    logging.disable(logging.CRITICAL)
    root=Path.cwd()/'run/npu-monitor'
    root.mkdir(parents=True,exist_ok=True)
    path=root/'state.json'
    state=json.loads(path.read_text(encoding='utf-8')) if path.exists() else dict(last_completed_window=0,hosts={})
    assert state['last_completed_window']==index-1,'monitor_window_already_completed_or_out_of_order'
    # 该锁随进程关闭自动释放，避免同时运行两份同会话采样。
    lock=(root/'monitor.lock').open('a+b')
    lock.seek(0);lock.write(b'0');lock.flush();lock.seek(0)
    if sys.platform=='win32':
        import msvcrt
        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
    else:
        import fcntl
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    destination=root/('window-'+str(index).zfill(6)+'.json')
    assert not destination.exists(),'window_receipt_exists_do_not_replay'
    source_root=Path(__file__).resolve().parent
    counts=(source_root/'counts.py').read_text(encoding='utf-8')
    sampler=(source_root/'sampler_remote.py').read_text(encoding='utf-8')
    clients={}
    channels={}
    rows={}
    stop=threading.Event()
    signal.signal(signal.SIGTERM,lambda *_:stop.set())
    signal.signal(signal.SIGINT,lambda *_:stop.set())
    state_lock=threading.Lock()
    started=None
    checkpoint_errors=[]
    last_checkpoint_attempt=0.0
    report=dict(window_index=index,read_only=True,window_seconds=duration,sample_interval_seconds=interval,
        counting='sampled unique (boot_id,PID,start_ticks) per device; initial occupants excluded; cross-window deduplication',
        short_lived_processes_may_be_missed=True,npu_workloads_started=False)

    def checkpoint(force=False):
        nonlocal last_checkpoint_attempt
        now=time.monotonic()
        if not force and now-last_checkpoint_attempt<5:return
        last_checkpoint_attempt=now
        try:
            write_state(path,state)
        except OSError as exc:
            if len(checkpoint_errors)<8:
                checkpoint_errors.append(dict(at_china=china_now(),error_type=type(exc).__name__,detail=str(exc)[:240]))
            # 中间落盘失败不终止SSH读流；窗口结束必须成功保存去重状态。
            if force:raise

    def prepare(host):
        client=None
        try:
            client=connect(host)
            program='HOST='+repr(host)+'\n'+counts+'\n'+sampler
            command='timeout -k 10s '+str(duration+90)+'s python3 -u -B -c '+shlex.quote(program)
            stdin,stdout,stderr=client.exec_command(command,timeout=20)
            ready=json.loads(stdout.readline())
            assert ready.get('type')=='ready' and ready.get('host')==host
            stdout.channel.settimeout(duration+70)
            return host,client,(stdin,stdout,stderr),None
        except Exception as exc:
            if client is not None:client.close()
            return host,None,None,type(exc).__name__

    def collect(host):
        stdin,stdout,stderr=channels[host]
        row=dict(host=host,complete=False)
        stage='read_sample'
        try:
            for line in stdout:
                stage='parse_sample'
                message=json.loads(line)
                assert message.get('host')==host
                if message.get('type') not in ('sample','final'):continue
                with state_lock:
                    stage='update_state'
                    state['hosts'][host]=message.pop('state')
                    row.update(message)
                    if message['type']=='sample':row['last_sample_received_china']=china_now()
                    stage='checkpoint'
                    checkpoint()
                if message['type']=='final':
                    row['complete']=message['completed_window']
                    break
                stage='read_sample'
            # 当前查询异常不把上一次busy/idle状态冒充本窗口期末状态。
            code=stdout.channel.recv_exit_status()
            row['remote_exit_code']=code
            row['remote_stderr_bytes']=len(stderr.read())
            if code or row.get('type')!='final':
                row['complete']=False
                row['error']='sampler_did_not_finish_cleanly'
                for value in row.get('devices',{}).values():
                    value['last_has_process']=None
                    value['last_process_count']=None
        except Exception as exc:
            row['complete']=False
            row['error_type']=type(exc).__name__
            row['error_stage']=stage
            row['error_detail']=str(exc)[:240]
            for value in row.get('devices',{}).values():
                value['last_has_process']=None
                value['last_process_count']=None
        transport=clients[host].get_transport()
        row['ssh_transport_active']=bool(transport and transport.is_active())
        transport_error=transport.get_exception() if transport else None
        row['ssh_transport_error_type']=type(transport_error).__name__ if transport_error else None
        return row

    try:
        with ThreadPoolExecutor(max_workers=8) as pool:
            prepared=list(pool.map(prepare,HOSTS))
        for host,client,channel,error in prepared:
            if error:
                rows[host]=dict(host=host,complete=False,error_type=error,devices={})
            else:
                clients[host]=client;channels[host]=channel
        started=china_now()
        window_started_mono=time.monotonic()
        report['window_started_china']=started
        for host,(stdin,stdout,stderr) in channels.items():
            config=dict(window_seconds=duration,sample_interval_seconds=interval,devices=state['hosts'].get(host,{}))
            stdin.write(json.dumps(config)+'\n');stdin.flush()
        with ThreadPoolExecutor(max_workers=8) as pool:
            pending={pool.submit(collect,host):host for host in channels}
            while pending:
                done,_=wait(pending,timeout=.5,return_when=FIRST_COMPLETED)
                for future in done:
                    host=pending.pop(future);rows[host]=future.result()
                if stop.is_set():
                    for host in list(channels):
                        try:channels[host][0].write('STOP\n');channels[host][0].flush()
                        except Exception:pass
        if not stop.is_set():stop.wait(max(0,window_started_mono+duration-time.monotonic()))
        report['window_ended_china']=china_now()
        report['cancelled']=stop.is_set()
        report['nodes']=[rows.get(host,dict(host=host,complete=False,error='missing_result',devices={})) for host in HOSTS]
        report['all_hosts_completed']=all(row.get('complete') is True for row in report['nodes'])
        report['monitor_continues']=not stop.is_set()
        state['last_completed_window']=index
        state['last_report_ended_china']=report['window_ended_china']
        checkpoint(force=True)
        report['state_checkpoint_errors']=checkpoint_errors
        destination.write_text(json.dumps(report,indent=2),encoding='utf-8')
        report['saved_report']=str(destination)
        print(json.dumps(report))
        return 0 if report['all_hosts_completed'] else 1
    finally:
        for host,client in clients.items():
            try:channels[host][0].write('STOP\n');channels[host][0].flush()
            except Exception:pass
            client.close()
        lock.close()


if __name__=='__main__':sys.exit(main())
