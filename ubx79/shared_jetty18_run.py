import datetime
import json
import pathlib
import shlex
import subprocess
import sys

STAGE=pathlib.Path(r'C:\Users\c00987234\AppData\Local\Temp\ubx79-74a12b6-nco1vi48')
REVISION='db0d9527a6897c314f8c2e9a28783b8a10734c84'
SSH=['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','ServerAliveInterval=5','-o','ServerAliveCountMax=6']


def main():
    state=json.loads((STAGE/'peer-shared-jetty18-deploy-state.json').read_text())
    assert state['revision']==REVISION
    remote=state['remote']
    script=pathlib.Path(__file__).with_name('shared_jetty18_server.py')
    result=subprocess.run(['scp','-q','-o','BatchMode=yes',str(script),'root@90.90.93.79:'+remote+'/'],capture_output=True,text=True,timeout=40)
    assert result.returncode==0,result.stderr[-1000:]
    # 每个模式使用独立结果目录；续跑只跳过已验证的结果，不重写成功样本。
    for mode in ['shared','dedicated']:
        query="import pathlib,json; p=pathlib.Path("+repr(remote+'/'+mode+'-jetty18-each32-wqe8-across-matrix/same_zone_across_4p/wqe8/tokens576/result.json')+"); v=json.loads(p.read_text()) if p.exists() else None; assert v is None or (v['revision']=="+repr(REVISION)+" and v['payload_verified'] and v['worker_exit_checked'] and v['shared_jetty']=="+repr(mode=='shared')+"); print(int(v is not None))"
        check=subprocess.run(SSH+['root@90.90.93.79','python3 -c '+shlex.quote(query)],capture_output=True,text=True,timeout=30)
        assert check.returncode==0,check.stderr[-1300:]
        if check.stdout.strip()=='1':
            continue
        stamp=datetime.datetime.now().strftime('%Y%m%dT%H%M%S')
        debug=STAGE/('ssh-shared-jetty18-'+mode+'-'+stamp+'.log')
        command='env UBX_SHARED_JETTY_MODE='+mode+' python3 -u '+shlex.quote(remote+'/shared_jetty18_server.py')
        supervisor=command+'; task_exit=$?; echo REMOTE_RUNNER_EXIT=$task_exit; exit $task_exit'
        result=subprocess.run(SSH+['-vv','-E',str(debug),'root@90.90.93.79','bash -c '+shlex.quote(supervisor)],capture_output=True,text=True,timeout=350)
        log=STAGE/('shared-jetty18-'+mode+'-'+stamp+'.log')
        log.write_text(result.stdout+result.stderr,encoding='utf-8')
        print(json.dumps({'mode':mode,'ssh_exit':result.returncode,'saved_green_log':str(log)}),flush=True)
        if result.returncode:
            sys.stderr.write((result.stderr+chr(10)+result.stdout[-1800:])[-2300:])
            raise SystemExit(result.returncode)
    # 最终仅返回两档统计；校准/设备日志与完整原始时序留在各自测试目录。
    query="""import pathlib,json
root=pathlib.Path(REMOTE)
values=[]
for mode in ['shared','dedicated']:
 p=root/(mode+'-jetty18-each32-wqe8-across-matrix/same_zone_across_4p/wqe8/tokens576/result.json')
 v=json.loads(p.read_text())
 shared=mode=='shared'
 assert v['revision']==REVISION and v['payload_verified'] and v['worker_exit_checked']
 assert v['shared_jetty']==shared and v['tokens_per_jetty_per_peer']==32
 assert v['jettys_created_per_rank']==(18 if shared else 54) and v['forwarders_per_rank']==(18 if shared else 54)
 assert v['tokens_per_jetty']==(96 if shared else 32) and v['wqes_per_jetty']==(12 if shared else 4)
 assert v['metric']=='doorbell_to_tail_cqe_poll' and v['wqe_token_histogram_per_rank']=={'8':216}
 assert v['warmup']==10 and v['measured']==50 and v['total_send_bytes']==28311552
 values.append(v)
print(json.dumps({'both_cases_passed':True,'revision':REVISION,'workspace':str(root),'private_runtime':json.loads((root/'private-runtime.json').read_text()),'cases':values}))
""".replace('pathlib.Path(REMOTE)','pathlib.Path('+repr(remote)+')').replace('==REVISION','=='+repr(REVISION)).replace("'revision':REVISION","'revision':"+repr(REVISION))
    result=subprocess.run(SSH+['root@90.90.93.79','python3 -c '+shlex.quote(query)],capture_output=True,text=True,timeout=30)
    assert result.returncode==0,result.stderr[-1600:]
    assert len(result.stdout.encode())<18000
    print(result.stdout,end='')


if __name__=='__main__':
    main()
