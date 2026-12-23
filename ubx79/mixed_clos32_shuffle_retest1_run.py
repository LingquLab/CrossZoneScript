import datetime,json,pathlib,shlex,subprocess,sys
from shared_jetty48_abcabc_wqe16_run import SSH,STAGE
REVISION='7b963a6534a19fd1c6a25ec22cd5232113aa4f89'
def main():
    state=json.loads((STAGE/'mixed-clos32-shuffle-raattach-deploy-state.json').read_text())
    assert state['revision']==REVISION and state['remote'].startswith('/root/ubx79-mixed-clos32-shuffle-7b963a6-')
    remote=state['remote']
    script=pathlib.Path(__file__).with_name('mixed_clos32_shuffle_retest1_server.py')
    p=subprocess.run(['scp','-q','-o','BatchMode=yes','-o','ConnectTimeout=10',str(script),'root@90.90.93.79:'+remote+'/'],capture_output=True,text=True,timeout=35)
    assert p.returncode==0,p.stderr[-800:]
    p=subprocess.run(SSH+['root@90.90.93.79','python3 -u '+shlex.quote(remote+'/mixed_clos32_shuffle_retest1_server.py')],capture_output=True,timeout=700)
    log=STAGE/('mixed-clos32-shuffle-retest1-'+datetime.datetime.now().strftime('%Y%m%dT%H%M%S')+'.log')
    log.write_bytes(p.stdout+p.stderr)
    if p.returncode:
        sys.stderr.write((p.stdout[-3000:]+b'\n'+p.stderr[-1500:]).decode(errors='replace'))
        raise SystemExit(p.returncode)
    lines=[json.loads(x) for x in p.stdout.splitlines() if x.startswith(b'{')]
    result=next(v for v in reversed(lines) if v.get('requested_case_passed'))
    assert result['revision']==REVISION and result['tokens_per_wqe']==8 and result['traffic_mode']=='clos_only' and result['mesh_quiet_verified'] and result['clos_shared_jettys_per_rank']==32 and len(result['per_rank'])==16
    assert result['requested_retest_passed'] and len(result['round_system_duration_us'])==50
    assert result['wqe_order']=='shuffle' and result['shuffle_seed']==20261223
    assert result['per_queue_wqe_multiset_unchanged'] and result['serialized_plan_verified']
    assert len(json.dumps(result).encode())<24000
    print(json.dumps(result))
if __name__=='__main__':main()
