import datetime,json,pathlib,shlex,subprocess,sys
from shared_jetty48_abcabc_wqe16_run import SSH,STAGE
REVISION='9300b8f0dec0cdf150ff3e067a53e3fac9d87901'
def main():
    state=json.loads((STAGE/'mixed-bothshuffle48-raattach-deploy-state.json').read_text())
    assert state['revision']==REVISION and state['remote'].startswith('/root/ubx79-mixed-bothshuffle48-9300b8f-')
    remote=state['remote']
    script=pathlib.Path(__file__).with_name('mixed_bothshuffle48_wqe16_server.py')
    p=subprocess.run(['scp','-q','-o','BatchMode=yes','-o','ConnectTimeout=10',str(script),'root@90.90.93.79:'+remote+'/'],capture_output=True,text=True,timeout=35)
    assert p.returncode==0,p.stderr[-800:]
    p=subprocess.run(SSH+['root@90.90.93.79','python3 -u '+shlex.quote(remote+'/mixed_bothshuffle48_wqe16_server.py')],capture_output=True,timeout=700)
    log=STAGE/('mixed-bothshuffle48-wqe16-'+datetime.datetime.now().strftime('%Y%m%dT%H%M%S')+'.log')
    log.write_bytes(p.stdout+p.stderr)
    if p.returncode:
        sys.stderr.write((p.stdout[-3000:]+b'\n'+p.stderr[-1500:]).decode(errors='replace'))
        raise SystemExit(p.returncode)
    lines=[json.loads(x) for x in p.stdout.splitlines() if x.startswith(b'{')]
    result=next(v for v in reversed(lines) if v.get('requested_case_passed'))
    assert result['revision']==REVISION and result['tokens_per_wqe']==16 and result['traffic_mode']=='mixed' and result['mesh_data_enabled'] and result['clos_shared_jettys_per_rank']==48 and len(result['per_rank'])==16
    assert result['wqe_order']=='shuffle' and result['mesh_wqe_order']=='shuffle' and result['shuffle_seed']==20261223
    assert result['per_queue_wqe_multiset_unchanged'] and result['serialized_plan_verified']
    assert result['record_coverage_identical_to_wqe8'] and result['requested_wqe16_case_passed']
    assert len(json.dumps(result).encode())<24000
    print(json.dumps(result))
if __name__=='__main__':main()
