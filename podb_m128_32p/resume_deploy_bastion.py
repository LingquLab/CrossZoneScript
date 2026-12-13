"""Only repeat no-NPU verification on the already deployed, hash-fixed artifacts."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import hashlib,json,subprocess
from prepare_bastion import ROOT,HOSTS,COMMIT,rpc,command

def main():
    state=json.loads((ROOT/'offline-state.json').read_text());cfg=json.loads((ROOT/'deployment-input.json').read_text())
    assert state['build']['pass_'] and state['build']['prepared_cache']['native_cache_key_check']=='PASS'
    assert cfg['commits']=={'m128':COMMIT}
    digest=hashlib.sha256((ROOT/'verify_server.py').read_bytes()).hexdigest();cfg['script_hashes']['verify_server.py']=digest
    (ROOT/'deployment-input.json').write_text(json.dumps(cfg,indent=2))
    def one(host):
        try:
            command(['scp','-o','BatchMode=yes',str(ROOT/'verify_server.py'),str(ROOT/'deployment-input.json'),'root@'+host+':'+str(ROOT)+'/'],30)
            source='''import hashlib,json,pathlib,subprocess
root=pathlib.Path(ROOT_VALUE);cfg=json.loads((root/'deployment-input.json').read_text())
for name,digest in cfg['script_hashes'].items():assert hashlib.sha256((root/name).read_bytes()).hexdigest()==digest,name
p=subprocess.run(['docker','cp',str(root/'verify_server.py'),'deepep_test_zzy:'+str(root/'verify_server.py')],capture_output=True,text=True,timeout=20);assert p.returncode==0,p.stderr[-400:]
p=subprocess.run(['docker','exec','deepep_test_zzy','bash','-c','. /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1 && exec python3 '+str(root/'verify_server.py')],capture_output=True,text=True,timeout=100);assert p.returncode==0,p.stderr[-1200:]
r=json.loads(p.stdout);print(json.dumps(r))
'''.replace('ROOT_VALUE',repr(str(ROOT)))
            return dict(host=host,**rpc(host,source,115))
        except Exception as exc:return dict(host=host,pass_=False,error_type=type(exc).__name__,error=str(exc)[-2000:])
    with ThreadPoolExecutor(max_workers=4) as pool:nodes=list(pool.map(one,HOSTS))
    result=dict(stage='all_podb_32p_offline_deployment_verified',pass_=all(n['pass_'] for n in nodes),commits=cfg['commits'],nodes=nodes,npu_operator_launched=False,occupancy_checked=False,observed_at_utc=datetime.now(timezone.utc).isoformat())
    (ROOT/'deployment-state.json').write_text(json.dumps(result,indent=2));state['deployment']=result;state['pass_']=result['pass_']
    state['stage']='podb_32p_offline_ready' if result['pass_'] else 'offline_verification_failed';state['observed_at_utc']=result['observed_at_utc']
    if result['pass_']:state.pop('error',None);state.pop('error_type',None)
    (ROOT/'offline-state.json').write_text(json.dumps(state,indent=2));print(json.dumps(state));return 0 if result['pass_'] else 1
if __name__=='__main__':raise SystemExit(main())
