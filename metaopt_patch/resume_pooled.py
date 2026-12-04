"""Recover saved collections and finish only unstarted captures using reused SSH sessions."""
import concurrent.futures
import hashlib
import importlib.util
import json
import logging
from pathlib import Path
import sys
import threading
import time

ROOT=Path('evidence/metaopt-direct-source/b9fa296d4fac932a4488b81ca2615fb886a9b56d/metaopt_patch').resolve()
CACHED=Path('runs/ep64-metaopt-original-crlf-build/1/execution/source/route_allgather').resolve()
STATE=Path('evidence/metaopt-queued')


class Lease:
    def __init__(self,client):self.client=client
    def exec_command(self,*args,**kwargs):return self.client.exec_command(*args,**kwargs)
    def close(self):pass  # The owner closes real sessions after dependent phases finish.


def main():
    logging.getLogger('paramiko').setLevel(logging.CRITICAL)
    identity=json.loads((ROOT/'source-identity.json').read_text())
    for name,digest in identity['sha256'].items():assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==digest,name
    for name,digest in identity['cached_helper_sha256'].items():assert hashlib.sha256((CACHED/name).read_bytes().replace(b'\r\n',b'\n')).hexdigest()==digest,name
    sys.path[:0]=[str(ROOT),str(CACHED)]
    import paramiko
    from prepare import HOSTS,authentication
    import control
    assert json.loads((STATE/'deploy-repair-recovery.json').read_text())['all_ok']
    clients={};locks={host:threading.Lock() for host in HOSTS}
    def pooled(host):
        with locks[host]:
            client=clients.get(host)
            if client is not None and client.get_transport() is not None and client.get_transport().is_active():
                return Lease(client)
            if client is not None:client.close()
            for attempt in range(5):
                client=paramiko.SSHClient();client.load_system_host_keys()
                client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
                try:
                    client.connect(host,username='root',password=authentication(),timeout=8,
                        banner_timeout=8,auth_timeout=8,look_for_keys=False,allow_agent=False)
                    client.get_transport().set_keepalive(30)
                    clients[host]=client
                    return Lease(client)
                except Exception as error:
                    client.close()
                    if type(error).__name__!='AuthenticationException' or attempt==4:raise
                    time.sleep(min(2**attempt,8))
    control.connect=pooled
    before=[]
    for number in range(4):
        run=STATE/f'block_{number}.json';collect=STATE/f'collect_{number}.json'
        entry=dict(block=number,started=(STATE/f'block_{number}.started.json').exists())
        if run.exists():
            value=json.loads(run.read_text());entry['run_all_ok']=value['all_ok']
        if collect.exists():
            value=json.loads(collect.read_text());entry['collect_all_ok']=value['all_ok']
            if not value['all_ok']:
                entry['collection_errors']=[{k:v for k,v in row.items() if k!='ranks'} for row in value['results'] if not row.get('ok')]
                archive=STATE/f'collect_{number}.before-pooled.json'
                assert not archive.exists(),'Inspect prior pooled recovery before resuming'
                archive.write_bytes(collect.read_bytes())
        before.append(entry)
    control.save('pooled-resume-before.json',before)
    phases=[]
    try:
        # Establish authenticated sessions before any new NPU workload starts.
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(pooled,HOSTS))
        for number in range(1,4):
            run=STATE/f'block_{number}.json'
            if run.exists():
                saved=json.loads(run.read_text())
                assert saved['all_ok'],'Read failed run logs; never replay failed or ambiguous NPU work'
                value=control.main(dict(action='collect',block=number))
                phases.append(dict(block=number,reused_completed_test=True,collection_all_ok=value['all_ok']))
            else:
                assert not (STATE/f'block_{number}.started.json').exists(),'Inspect unknown run effects before continuing'
                value=control.main(dict(action='block',block=number))
                if value.get('status')=='WAITING_FOR_IDLE':
                    print(json.dumps(dict(before=before,phases=phases,waiting=value)))
                    return
                phases.append(dict(block=number,reused_completed_test=False,run_all_ok=value['all_ok'],collection_all_ok=value['collection']['all_ok']))
        spec=importlib.util.spec_from_file_location('metaopt_final_summary',ROOT/'summarize.py')
        summary=importlib.util.module_from_spec(spec);spec.loader.exec_module(summary)
        result=summary.summarize()
        control.save('pooled-resume-phases.json',phases)
        output=dict(before=before,phases=phases,summary=result)
        assert len(json.dumps(output).encode())<=65000,'Read saved summary with a smaller projection'
        print(json.dumps(output))
    finally:
        for client in clients.values():client.close()


if __name__=='__main__':main()
