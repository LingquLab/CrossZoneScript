import datetime,json,pathlib,shlex,subprocess,sys
from shared_jetty48_abcabc_wqe16_run import SSH,STAGE
REVISION='7f3c565e14864e574339984ecb9e44b3e2208318'
def main():
    state=json.loads((STAGE/'clos-six-peer48-raattach-deploy-state.json').read_text())
    assert state['revision']==REVISION and state['remote'].startswith('/root/ubx79-clos-six-peer48-7f3c565-')
    remote=state['remote']
    script=pathlib.Path(__file__).with_name('clos_six_peer_resume_server.py')
    p=subprocess.run(['scp','-q','-o','BatchMode=yes','-o','ConnectTimeout=10',str(script),'root@90.90.93.79:'+remote+'/'],capture_output=True,text=True,timeout=35)
    assert p.returncode==0,p.stderr[-800:]
    p=subprocess.run(SSH+['root@90.90.93.79','python3 -u '+shlex.quote(remote+'/clos_six_peer_resume_server.py')],capture_output=True,timeout=1250)
    log=STAGE/('clos-six-peer48-resume-'+datetime.datetime.now().strftime('%Y%m%dT%H%M%S')+'.log')
    log.write_bytes(p.stdout+p.stderr)
    if p.returncode:
        sys.stderr.write((p.stdout[-3000:]+b'\n'+p.stderr[-1500:]).decode(errors='replace'))
        raise SystemExit(p.returncode)
    lines=[json.loads(x) for x in p.stdout.splitlines() if x.startswith(b'{')]
    result=next(v for v in reversed(lines) if v.get('requested_case_passed'))
    assert result['revision']==REVISION and result['tokens_per_wqe']==8 and result['clos_shared_jettys_per_rank']==48
    assert result['traffic_mode']=='clos_only' and result['mesh_quiet_verified']
    assert [c['clos_peers'] for c in result['cases']]==[5,6]
    assert [c['system']['bytes'] for c in result['cases']]==[142389248,155934720]
    assert all(len(c['per_rank'])==16 and len(c['round_system_us'])==50 for c in result['cases'])
    assert len(json.dumps(result).encode())<24000
    print(json.dumps(result))
if __name__=='__main__':main()
