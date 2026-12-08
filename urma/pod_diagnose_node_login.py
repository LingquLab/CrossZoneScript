"""读取指定节点保存的认证错误，并查询SSH认证方法；不提交密码，不修改远端或运行NPU。"""
import argparse
import json
from pathlib import Path
import re

from native_ssh_probe import probe,read_credentials


def main(args):
    report=dict(scope='saved SSH error and no-password authentication negotiation only',npu_test_run=False,password_submitted=False)
    file=Path.cwd()/'pod94-ssh-key/summary.json'
    if file.is_file():
        saved=json.loads(file.read_text());report['key_status']={key:saved.get(key) for key in ('status','verified_nodes','expected_nodes','fingerprint','saved_preparation')}
        report['target_node']=[row for row in saved.get('nodes',[]) if row.get('host')==args['host']]
    path=Path.cwd()/'pod94-ssh-key/6-authorize-key.log'
    if path.is_file():
        text=path.read_text(encoding='utf-8',errors='replace')
        _,password,_,_=read_credentials(args['credential_file'],args['host']);text=text.replace(password,'<redacted>');del password
        lines=[line[:220] for line in text.splitlines() if re.search('Permission denied|Connection|refused|askpass|expired|Too many|Host key|Load key|authentication',line,re.I)]
        report['saved_error_excerpt']=lines[-6:]
    report['diagnostic']=probe(dict(args,mode='auth-diagnosis'))
    print(json.dumps(report))
    return 0


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))))
