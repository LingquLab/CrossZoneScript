"""优先使用已经逐机验证的本任务SSH key；保留文档密码备用，不修改全局SSH配置。"""
import json
from pathlib import Path


def registry_path():
    return Path.home()/'.ssh/tilexr-pod94-86d5.json'


def auth_options(args,host,user,port):
    mode=args.get('ssh_auth','auto');assert mode in ('auto','key','password')
    identity=None
    path=registry_path()
    if mode!='password' and path.is_file():
        record=json.loads(path.read_text())
        candidate=Path(record['identity_file'])
        if record.get('version')==1 and candidate.is_file() and record.get('verified_hosts',{}).get(f'{user}@{host}:{port}'):
            identity=candidate
    if mode=='key':assert identity is not None,'SSH_KEY_NOT_VERIFIED_FOR_HOST'
    if identity:
        return ['-o','PreferredAuthentications=publickey' if mode=='key' else 'PreferredAuthentications=publickey,password',
                '-o','PubkeyAuthentication=yes','-o','IdentitiesOnly=yes','-i',identity.as_posix()]
    return ['-o','PreferredAuthentications=password','-o','PubkeyAuthentication=no']
