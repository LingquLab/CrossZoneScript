"""核验用户明确提供的八台root密码登录；凭据仅从绑定会话读取并留在内存中。"""
import argparse
import concurrent.futures
import importlib.util
import json
import logging
from pathlib import Path
import re
import socket
import sys

SESSION='87ef4a5a-45a8-4f49-876d-66956ed3c0b5'
HOSTS=['141.61.94.'+str(n) for n in (99,103,107,111,139,143,147,151)]

def strings(value):
    if isinstance(value,str):yield value
    elif isinstance(value,dict):
        for item in value.values():yield from strings(item)
    elif isinstance(value,list):
        for item in value:yield from strings(item)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--args-file',type=Path)
    args=parser.parse_args()
    assert not args.args_file or json.loads(args.args_file.read_text())=={},'unexpected_arguments'
    logging.disable(logging.CRITICAL)
    assert importlib.util.find_spec('paramiko') is not None,'paramiko_not_available'
    import paramiko
    try:
        from cross_zone.hapi import HapiClient
    except ImportError:
        parent=Path.cwd().parents[1]
        assert (parent/'cross_zone/hapi.py').is_file(),'bridge_client_not_available'
        sys.path.insert(0,str(parent))
        from cross_zone.hapi import HapiClient
    state=Path.cwd()
    assert state.name==SESSION,'session_working_directory_mismatch'
    parent=state.parents[1]
    candidates=[parent/'config.local.json',parent/'config.windows.json']
    candidates+=sorted(parent.glob('config*.json'))[:16]
    config=None
    for path in dict.fromkeys(candidates):
        if not path.is_file():continue
        try:item=json.loads(path.read_text(encoding='utf-8-sig'))
        except (ValueError,OSError):continue
        if isinstance(item,dict) and item.get('hub_url') and isinstance(item.get('access_key'),str) and item['access_key'] and not item['access_key'].startswith('REPLACE_'):
            config=item;break
    assert config is not None,'configured_bridge_auth_not_available'
    client=HapiClient(config['hub_url'],config['access_key'],timeout=15)
    response=client.messages(SESSION,limit=60)
    credentials=None
    for row in sorted(response.get('messages',[]),key=lambda x:x.get('seq',0),reverse=True):
        for text in strings(row.get('content',{})):
            if 'root' not in text or '用户名' not in text:continue
            pairs=dict(re.findall(r'(?m)^\s*(141\.61\.94\.\d{1,3})[ \t]+([^\s]+)[ \t]*$',text))
            if set(pairs)==set(HOSTS):credentials=pairs;break
        if credentials:break
    assert credentials is not None,'authorized_host_credentials_not_found_in_bound_session'
    config=None;client=None;response=None
    known=state/'ssh-eight-known-hosts'
    if not known.exists():
        with known.open('x'):pass
    # 并行连接分别保存主机key会竞争同一文件；key先留每个client内存，结束后串行合并。
    class RememberNewHost(paramiko.MissingHostKeyPolicy):
        def missing_host_key(self,client,hostname,key):
            client.get_host_keys().add(hostname,key.get_name(),key)
    def login(host):
        ssh=paramiko.SSHClient()
        ssh.load_system_host_keys()
        ssh.load_host_keys(str(known))
        ssh.set_missing_host_key_policy(RememberNewHost())
        result=dict(host=host,user='root',port=22,attempts=1,authenticated=False)
        try:
            ssh.connect(host,port=22,username='root',password=credentials[host],allow_agent=False,look_for_keys=False,
                        timeout=8,auth_timeout=12,banner_timeout=8)
            result['authenticated']=True
            stdin,stdout,stderr=ssh.exec_command('hostname; id -un',timeout=10)
            stdin.close()
            content=stdout.read(2048).decode('utf-8',errors='replace').splitlines()
            code=stdout.channel.recv_exit_status()
            result.update(command_exit_code=code,hostname=content[0].strip() if content else None,
                          remote_user=content[-1].strip() if content else None)
            if not (code==0 and result['remote_user']=='root' and re.fullmatch(r'[A-Za-z0-9_.-]{1,128}',result['hostname'] or '')):
                result.pop('hostname',None);result.pop('remote_user',None);result['identity_verified']=False
            else:result['identity_verified']=True
        except paramiko.BadHostKeyException:result['reason']='host_key_mismatch'
        except paramiko.AuthenticationException:result['reason']='authentication_failed'
        except paramiko.ssh_exception.NoValidConnectionsError:result['reason']='connection_failed'
        except (socket.timeout,TimeoutError):result['reason']='timeout'
        except paramiko.SSHException:result['reason']='ssh_protocol_error'
        except OSError:result['reason']='network_or_io_error'
        finally:
            keys=list(ssh.get_host_keys().items())
            ssh.close()
        return result,keys
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:attempts=list(pool.map(login,HOSTS))
    credentials.clear()
    keys=paramiko.HostKeys(str(known))
    for result,records in attempts:
        for hostname,algorithms in records:
            for algorithm,key in algorithms.items():keys.add(hostname,algorithm,key)
    keys.save(str(known))
    reports=[result for result,_ in attempts]
    assert len(reports)==8 and [row['host'] for row in reports]==HOSTS
    report=dict(inspection_complete=True,hosts=reports,successful_logins=sum(row.get('identity_verified',False) for row in reports),
                all_logins_succeeded=all(row.get('identity_verified',False) for row in reports),
                remote_commands=['hostname','id -un'],remote_configuration_modified=False,npu_tests_started=False,
                credentials_saved_to_files=False)
    (state/'ssh-eight-login-result.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,ensure_ascii=True))

if __name__=='__main__':
    try:main()
    except Exception as error:
        reason=str(error) if isinstance(error,AssertionError) else type(error).__name__
        print(json.dumps(dict(inspection_complete=False,reason=reason,remote_configuration_modified=False)),file=sys.stdout)
        raise SystemExit(1)
