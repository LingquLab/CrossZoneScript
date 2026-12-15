"""Read the failed SSH-stage log, verify no trial ran, then resume the authorized test once."""
import argparse
import contextlib
import json
import os
from pathlib import Path
import re
import runpy

QUERY=r'''import json,pathlib,sys
root=pathlib.Path(sys.argv[1]);status=root/'build-status.txt'
print(json.dumps({'read_only':True,'root_exists':root.exists(),
 'build_status':status.read_text().strip() if status.is_file() else None,
 'trial_directories':[p.name for p in root.glob('operator-full-trial*') if p.is_dir()]}))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert args['host']=='root@90.90.93.79' and re.fullmatch('[0-9a-f]{40}',args['revision'])
    assert args['revision']=='d595cca85ba84b5d059a04284f4d56f12d5d2946'
    folder=Path(__file__).resolve().parent;prefix=args['revision'][:12]
    log=Path('urma-ep16-stage-79-'+prefix+'.log')
    observations={'read_only':True,'stage_log_found':log.is_file()}
    if log.is_file():
        # 仅返回SSH连接诊断行，不导出整个构建日志或环境信息。
        lines=log.read_text(encoding='utf-8',errors='replace').splitlines()
        matches=[line for line in lines if re.search(
            r'Permission denied|Connection refused|Connection timed out|No route to host|'
            r'REMOTE HOST IDENTIFICATION|Host key verification failed|Could not resolve|'
            r'Connection closed|kex_exchange|ssh:',line,re.I)]
        observations['ssh_diagnostics']=[re.sub(r'[\x00-\x1f\x7f]',' ',s)[:260] for s in matches[-4:]]
    remote=runpy.run_path(str(folder/'operator_full_run.py'))['remote']
    receipt=Path('operator-full-'+prefix+'-stage-recovery-probe.green.log')
    result=remote(args['host'],['python3','-','/root/ubx-ep16-urma-'+prefix],QUERY.encode(),timeout=45)
    receipt.write_bytes(result.stdout+result.stderr)
    observations['ssh_probe_exit']=result.returncode
    if result.returncode:
        print(json.dumps(observations,separators=(',',':')),flush=True)
        raise SystemExit(10)
    state=json.loads(result.stdout);observations['server']=state
    print(json.dumps(observations,separators=(',',':')),flush=True)
    assert not state['trial_directories'],'prior trial evidence exists; inspect before any rerun'
    assert not state['root_exists'] or state['build_status']=='complete 0','partial build retained; no build replay'
    work=Path('operator-full-'+prefix+'-ssh-recovery1').resolve();work.mkdir()
    invoke=runpy.run_path(str(folder/'operator_full_build_measure.py'))['invoke']
    # 初次SSH检查未产生测试副作用；独立本地目录避免覆盖失败请求的日志和journal。
    before=Path.cwd()
    try:
        os.chdir(work)
        invoke(folder/'operator_full_assist_detail.py',args,'resume.args.json')
    finally:
        os.chdir(before)


if __name__=='__main__':main()
