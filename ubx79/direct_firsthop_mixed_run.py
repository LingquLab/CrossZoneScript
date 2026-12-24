import datetime,json,pathlib,shlex,subprocess,sys
from shared_jetty48_abcabc_wqe16_run import SSH,STAGE
REVISION='7dd29904341387f8c7843930e70ad662de212dda'
def main():
    state=json.loads((STAGE/'direct-firsthop-mixed48-raattach-deploy-state.json').read_text())
    assert state['revision']==REVISION and state['remote'].startswith('/root/ubx79-direct-firsthop-mixed48-7dd2990-')
    remote=state['remote']
    script=pathlib.Path(__file__).with_name('direct_firsthop_mixed_server.py')
    p=subprocess.run(['scp','-q','-o','BatchMode=yes','-o','ConnectTimeout=10',str(script),'root@90.90.93.79:'+remote+'/'],capture_output=True,text=True,timeout=35)
    assert p.returncode==0,p.stderr[-800:]
    p=subprocess.run(SSH+['root@90.90.93.79','python3 -u '+shlex.quote(remote+'/direct_firsthop_mixed_server.py')],capture_output=True,timeout=1250)
    log=STAGE/('direct-firsthop-mixed48-'+datetime.datetime.now().strftime('%Y%m%dT%H%M%S')+'.log')
    log.write_bytes(p.stdout+p.stderr)
    if p.returncode:
        sys.stderr.write((p.stdout[-3000:]+b'\n'+p.stderr[-1500:]).decode(errors='replace'))
        raise SystemExit(p.returncode)
    lines=[json.loads(x) for x in p.stdout.splitlines() if x.startswith(b'{')]
    result=next(v for v in reversed(lines) if v.get('requested_case_passed'))
    assert result['revision']==REVISION and result['tokens_per_wqe']==8 and result['clos_shared_jettys_per_rank']==48
    assert result['traffic_mode']=='mixed' and not result['mesh_quiet_verified']
    assert [c['clos_peers'] for c in result['cases']]==[5]
    assert [c['system']['bytes'] for c in result['cases']]==[129548288]
    assert all(len(c['per_rank'])==16 and len(c['round_system_us'])==50 for c in result['cases'])
    assert len(json.dumps(result).encode())<24000
    print(json.dumps(result))
if __name__=='__main__':main()
