"""One new admission run after positive no-launch audit; never replay the old claim."""
import concurrent.futures,hashlib,json,pathlib,runpy,sys,traceback,uuid,subprocess

def main():
    assets=pathlib.Path(__file__).resolve().parent
    state=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829')
    series=state/'cann93-deepep-f958288f'
    audit=series/('private-guard-admission-recovery-audit-'+uuid.uuid4().hex[:12]);audit.mkdir()
    with (series/'private-guard-admission-recovery-request-once.json').open('x') as f:
        json.dump({'status':'READ_ONLY_PRIOR_AUDIT','archive':str(audit),'device_launch':False},f)
    try:
        manifest=json.loads((assets/'files.sha256.json').read_text())
        for name,sha in manifest.items():assert hashlib.sha256((assets/name).read_bytes()).hexdigest()==sha,name
        tests=subprocess.run([sys.executable,'-m','unittest','-v','test_coordinator_recovery','test_no_launch_proof'],cwd=str(assets),capture_output=True,text=True,timeout=30)
        (audit/'offline-tests.stdout').write_text(tests.stdout);(audit/'offline-tests.stderr').write_text(tests.stderr)
        assert tests.returncode==0 and 'Ran 11 tests' in tests.stderr,tests.stderr[-1200:]
        old_claim=series/'private-guard-all93-baseline-once.json'
        raw=old_claim.read_bytes();old=json.loads(raw)
        assert old['status']=='RESULT_CAPTURED' and old.get('cleanup_confirmed') is True
        root=old['root'];assert root=='/root/deepep-test-validation/private-guard-all93-1ce0fc3a1ce2'
        prior=pathlib.Path(old['archive']);assert prior.name=='private-guard-all93-1ce0fc3a1ce2'
        (audit/'prior-claim.json').write_bytes(raw)
        co=json.loads((prior/'distributed-execution.json').read_text())
        (audit/'prior-distributed-execution.json').write_text(json.dumps(co,indent=2))
        events=[]
        for f in prior.rglob('coordinator.jsonl'):
            assert f.stat().st_size<64*1024*1024,'Coordinator log too large for bounded audit'
            for line in f.read_text().splitlines():
                row=json.loads(line)
                if row.get('event')=='peer_event' and (row.get('payload') or {}).get('event')=='started':
                    events.append({'file':str(f),'host':row.get('host'),'payload':row['payload']})
        (audit/'prior-started-events.json').write_text(json.dumps(events,indent=2))
        m=runpy.run_path(str(state/'productfa10-performance-driver.py'))
        def read(host):
            code='ROOT='+repr(root)+'\n'+(assets/'prove_no_launch_remote.py').read_text()
            return {'host':host,'evidence':m['remote'](host,code,45)}
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            rows=list(pool.map(read,['90.90.93.83','90.90.93.86']))
        (audit/'prior-no-launch-and-occupancy.json').write_text(json.dumps(rows,indent=2))
        assert all(x['evidence']['no_launch_proved'] is True for x in rows)
        assert not events,'Coordinator emitted real started event despite remote no-launch proof; inconsistency requires review'
        assert old_claim.read_bytes()==raw,'Old claim changed during read-only audit'
        summary={'prior_no_launch_proved':True,'coordinator_launch_intent':co.get('launch_released'),'coordinator_reported_started_hosts':co.get('started_hosts'),'actual_started_events':0,'old_claim_preserved':True,'audit':str(audit),'hosts':[]}
        for row in rows:
            v=row['evidence'];summary['hosts'].append({'host':row['host'],'guard_count':len(v['guards']),'foreign_observation_count':v['foreign_observation_count'],'foreign':v['foreign_identity_observations'][:4],'worker_counts':v['worker_counts'],'cache_empty':True,'ledger_absent':True,'live_after':v['live_after']})
        (audit/'audit-summary.json').write_text(json.dumps(summary,indent=2))
        # Full audit stays green. The launch prints one bounded terminal summary.
        sys.path.insert(0,str(assets))
        import recovery_launch
        bounded={'archive':str(audit),'no_launch_proved':True,'coordinator_reported_started_hosts':co.get('started_hosts'),'actual_started_events':0,'foreign':[]}
        for host in summary['hosts']:
            for observation in host['foreign'][:2]:
                bounded['foreign'].append({'host':host['host'],'card':observation['card'],'pids':observation['foreign_pids'],'identities':[{k:x.get(k) for k in ('pid','classification','reason','identity','started_utc')} for x in observation['identity_observations'][:2]]})
        recovery_launch._execute(prior_audit=bounded)
    except SystemExit:
        raise
    except Exception as exc:
        result={'task_status':'FAILED','baseline_status':'NOT_ACCEPTED','execution_status':'RECOVERY_STOPPED_INSPECT_SAVED_EVIDENCE','error':type(exc).__name__+': '+str(exc)[-700:],'audit':str(audit),'replay_allowed':False}
        (audit/'terminal-error.json').write_text(json.dumps(result,indent=2));(audit/'traceback.txt').write_text(traceback.format_exc())
        print(json.dumps(result));raise SystemExit(1)
if __name__=='__main__':main()
