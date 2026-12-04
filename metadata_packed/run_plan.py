"""Reuse authenticated sessions and execute only phases without saved effects."""
import argparse
import concurrent.futures
import json
import logging
from pathlib import Path
import sys
import threading
import time

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parent/'route_allgather')]
import control
from prepare import HOSTS,authentication


class Lease:
    def __init__(self,client):self.client=client
    def exec_command(self,*args,**kwargs):return self.client.exec_command(*args,**kwargs)
    def close(self):pass


def main(options):
    import paramiko
    logging.getLogger('paramiko').setLevel(logging.CRITICAL)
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
                    client.get_transport().set_keepalive(30);clients[host]=client
                    return Lease(client)
                except Exception as error:
                    client.close()
                    if type(error).__name__!='AuthenticationException' or attempt==4:raise
                    time.sleep(min(2**attempt,8))
    control.connect=pooled
    state=control.STATE;state.mkdir(parents=True,exist_ok=True)
    phases=[]
    try:
        # No NPU work until all hosts can be authenticated and runtime hashes audited.
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:list(pool.map(pooled,HOSTS))
        if options['action']=='prepare':
            for action in ('prepare','deploy'):
                saved=state/f'{action}.json'
                if saved.exists():
                    value=json.loads(saved.read_text())
                    assert value.get('ok',value.get('all_ok',False)),'Inspect failed or ambiguous preparation effects'
                else:
                    value=control.main(dict(action=action))
                phases.append(dict(action=action,ok=value.get('ok',value.get('all_ok',False))))
            return dict(phases=phases,npu_work_started=False)
        assert options['action']=='blocks'
        blocks=options['blocks'];assert blocks in ([0],[1],[2,3])
        for number in blocks:
            saved=state/f'block_{number}.json'
            if saved.exists():
                value=json.loads(saved.read_text());assert value['all_ok'],'Inspect failed run; do not replay NPU work'
                collected=control.main(dict(action='collect',block=number))
                phases.append(dict(block=number,reused_saved_test=True,run_all_ok=True,collect_all_ok=collected['all_ok']))
            else:
                assert not (state/f'block_{number}.started.json').exists(),'Inspect unknown run effects first'
                value=control.main(dict(action='block',block=number))
                if value.get('status')=='WAITING_FOR_IDLE':return dict(phases=phases,waiting=value)
                phases.append(dict(block=number,reused_saved_test=False,run_all_ok=value['all_ok'],collect_all_ok=value['collection']['all_ok']))
        if blocks==[2,3]:
            import summarize
            value=summarize.summarize()
            return dict(phases=phases,summary=value)
        return dict(phases=phases)
    finally:
        for client in clients.values():client.close()


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    result=main(json.loads(parser.parse_args().args_file.read_text()))
    output=json.dumps(result);assert len(output.encode())<=65000
    print(output)
