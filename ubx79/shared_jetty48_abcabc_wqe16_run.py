import datetime
import json
import pathlib
import shlex
import subprocess
import sys

STAGE=pathlib.Path(r'C:\Users\c00987234\AppData\Local\Temp\ubx79-74a12b6-nco1vi48')
REVISION='6551c92e40c857e4a1a4d7de9c6320902665d302'
SSH=['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','ServerAliveInterval=5','-o','ServerAliveCountMax=6']


def main():
    state=json.loads((STAGE/'shared-jetty48-abcabc-wqe16-deploy-state.json').read_text())
    assert state['revision']==REVISION
    remote=state['remote']
    assert remote.startswith('/root/ubx79-shared48-abcabc-6551c92-') and chr(10) not in remote
    script=pathlib.Path(__file__).with_name('shared_jetty48_abcabc_wqe16_server.py')
    result=subprocess.run(['scp','-q','-o','BatchMode=yes',str(script),'root@90.90.93.79:'+remote+'/'],capture_output=True,text=True,timeout=40)
    assert result.returncode==0,result.stderr[-1000:]
    case=remote+'/shared-jetty48-abcabc-wqe16-across-matrix/same_zone_across_4p/wqe16/tokens1536/result.json'
    # 只跳过相同提交下已通过的档位；失败和中断记录留在原尝试目录。
    query="import pathlib,json;p=pathlib.Path("+repr(case)+");v=json.loads(p.read_text()) if p.exists() else None;assert v is None or (v['revision']=="+repr(REVISION)+" and v['payload_verified'] and v['worker_exit_checked'] and v['shared_jetty']);print(int(v is not None))"
    check=subprocess.run(SSH+['root@90.90.93.79','python3 -c '+shlex.quote(query)],capture_output=True,text=True,timeout=30)
    assert check.returncode==0,check.stderr[-1300:]
    if check.stdout.strip()!='1':
        stamp=datetime.datetime.now().strftime('%Y%m%dT%H%M%S')
        debug=STAGE/('ssh-shared-jetty48-abcabc-wqe16-'+stamp+'.log')
        command='python3 -u '+shlex.quote(remote+'/shared_jetty48_abcabc_wqe16_server.py')
        supervisor=command+'; task_exit=$?; echo REMOTE_RUNNER_EXIT=$task_exit; exit $task_exit'
        result=subprocess.run(SSH+['-vv','-E',str(debug),'root@90.90.93.79','bash -c '+shlex.quote(supervisor)],capture_output=True,text=True,timeout=350)
        log=STAGE/('shared-jetty48-abcabc-wqe16-'+stamp+'.log');log.write_text(result.stdout+result.stderr,encoding='utf-8')
        print(json.dumps({'ssh_exit':result.returncode,'saved_green_log':str(log)}),flush=True)
        if result.returncode:
            sys.stderr.write((result.stderr+chr(10)+result.stdout[-1800:])[-2300:]);raise SystemExit(result.returncode)
    query="""import pathlib,json
root=pathlib.Path(REMOTE)
p=root/'shared-jetty48-abcabc-wqe16-across-matrix/same_zone_across_4p/wqe16/tokens1536/result.json'
v=json.loads(p.read_text())
assert v['revision']==REVISION and v['payload_verified'] and v['worker_exit_checked']
assert v['shared_jetty'] and v['queue_alias_verified'] and v['targets_per_jetty']==3
assert v['sq_order']=='ABCABC' and v['wqes_per_rank']==288
assert v['tokens_per_peer']==1536 and v['tokens_per_jetty_per_peer']==32 and v['tokens_per_jetty']==96
assert v['jettys_created_per_rank']==48 and v['jettys_active_per_rank']==48 and v['forwarders_per_rank']==48
assert v['tokens_per_wqe']==16 and v['wqes_per_jetty']==6 and v['wqe_token_histogram_per_rank']=={'16':288}
assert v['metric']=='doorbell_to_tail_cqe_poll' and v['warmup']==10 and v['measured']==50 and v['total_send_bytes']==75497472
print(json.dumps({'requested_case_passed':True,'reused_verified_build':False,'artifact_sha256':json.loads((root/'build-artifacts.json').read_text()),'revision':REVISION,'workspace':str(root),'private_runtime':json.loads((root/'private-runtime.json').read_text()),'cases':[v]}))
""".replace('pathlib.Path(REMOTE)','pathlib.Path('+repr(remote)+')').replace('==REVISION','=='+repr(REVISION)).replace("'revision':REVISION","'revision':"+repr(REVISION))
    result=subprocess.run(SSH+['root@90.90.93.79','python3 -c '+shlex.quote(query)],capture_output=True,text=True,timeout=30)
    assert result.returncode==0,result.stderr[-1600:]
    assert len(result.stdout.encode())<14000
    print(result.stdout,end='')


if __name__=='__main__':
    main()
