"""只读已保存诊断，输出布尔结论；不输出日志或凭据，不建立SSH连接。"""
import argparse
import json
from pathlib import Path


def main(args):
    path=Path.cwd()/'runs/pod94-diagnose-node147-login/1/execution/stdout.log'
    data=json.loads(path.read_text(encoding='utf-8'))
    diagnostic=data.get('diagnostic',{})
    target=data.get('target_node',[{}])
    excerpt='\n'.join(data.get('saved_error_excerpt',[])).lower()
    result=dict(saved_diagnosis_read=True,remote_action_repeated=False,
                helper_matches_document=bool(diagnostic.get('askpass_matches_document')),
                local_helper_succeeded=diagnostic.get('askpass_local_exit_code')==0,
                credential_was_submitted=bool(diagnostic.get('password_submitted_to_server')),
                server_offers_password='password' in diagnostic.get('server_auth_methods',[]),
                server_offers_publickey='publickey' in diagnostic.get('server_auth_methods',[]),
                saved_rejection_is_permission_denied='permission denied' in excerpt,
                target_key_verified=any(row.get('verified') for row in target))
    if args.get('credential_file'):
        from native_ssh_probe import read_credentials
        _,value,_,_=read_credentials(args['credential_file'],args['host'])
        result['credential_has_markdown_wrapper']=len(value)>1 and value.startswith('`') and value.endswith('`')
        result['credential_has_outer_quotes']=len(value)>1 and value[0]==value[-1] and value[0] in ('\"',"'")
        result['credential_has_control_or_invisible_characters']=any(ord(c)<32 or c in '\ufeff\u200b\u200c\u200d' for c in value)
        del value
    print(json.dumps(result))
    return 0


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--args-file',required=True)
    raise SystemExit(main(json.loads(Path(p.parse_args().args_file).read_text(encoding='utf-8'))))
