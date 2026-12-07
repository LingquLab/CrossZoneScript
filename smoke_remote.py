"""通过ArcVexa batch运行EP16 smoke；只使用已有SDK，不进行DeepEP适配或修改源码。"""
import concurrent.futures
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import signal
import subprocess
import sys

ROOT=Path('/home/c00996840/ai/ArcVexa')
OUT=ROOT/'run/experiments/a5-platform-ep16-smoke-20261207'
PEER='141.62.19.63'
INFO=Path('/etc/hccl_rootinfo.json')

def rootinfo(action):
    OUT.mkdir(parents=True,exist_ok=True)
    state=OUT/'rootinfo-operation.json'
    if action=='disable':
        assert not state.exists(),'previous_smoke_rootinfo_state_exists'
        assert INFO.is_file() and not INFO.is_symlink() and occupied()['idle']
        backup=OUT/'rootinfo-before.json';assert not backup.exists()
        stat=INFO.stat();shutil.copy2(INFO,backup)
        digest=hashlib.sha256(backup.read_bytes()).hexdigest()
        assert hashlib.sha256(INFO.read_bytes()).hexdigest()==digest
        record=dict(sha256=digest,backup=str(backup),mode=stat.st_mode & 0o777,uid=stat.st_uid,gid=stat.st_gid,restored=False)
        state.write_text(json.dumps(record,indent=2));INFO.unlink()
        return dict(removed=True,sha256=digest)
    record=json.loads(state.read_text());backup=Path(record['backup'])
    assert hashlib.sha256(backup.read_bytes()).hexdigest()==record['sha256']
    if INFO.exists() and hashlib.sha256(INFO.read_bytes()).hexdigest()!=record['sha256']:
        shutil.copy2(INFO,OUT/'rootinfo-created-during-smoke.json')
    temporary=INFO.with_name('hccl_rootinfo.json.arcvexa-smoke-restore');assert not temporary.exists()
    shutil.copy2(backup,temporary);temporary.chmod(record['mode']);os.chown(temporary,record['uid'],record['gid'])
    os.replace(temporary,INFO);assert hashlib.sha256(INFO.read_bytes()).hexdigest()==record['sha256']
    record['restored']=True;state.write_text(json.dumps(record,indent=2))
    return dict(restored=True,sha256=record['sha256'])

def occupied():
    def probe(i):
        p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(i)],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=8)
        text=p.stdout.decode(errors='replace')
        return dict(device=i,idle=p.returncode==0 and 'No process in device.' in text and not re.search(r'Process id\s*:',text))
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:devices=list(pool.map(probe,range(8)))
    own=[]
    for p in Path('/proc').iterdir():
        if not p.name.isdigit():continue
        try:
            cmd=(p/'cmdline').read_bytes().replace(b'\0',b' ').decode(errors='replace')
        except OSError:continue
        if str(ROOT/'arcvexa')+' _operator ' in cmd:own.append(int(p.name))
    return dict(host=__import__('socket').gethostname(),devices=devices,idle=all(x['idle'] for x in devices),live_operator_pids=own)

def peer_action(args):
    command=shlex.join(['python3',str(Path(__file__).resolve()),*args])
    p=subprocess.run(['ssh','-n','-F',str(ROOT/'.arcvexa/ssh/clos.conf'),PEER,command],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
    assert p.returncode==0,'peer_action_failed'
    return json.loads(p.stdout)

def peer_check():return peer_action(['--occupancy'])

def main():
    import argparse
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--run',action='store_true');parser.add_argument('--occupancy',action='store_true');parser.add_argument('--rootinfo',choices=['disable','restore'])
    args=parser.parse_args();os.chdir(ROOT)
    if args.occupancy:print(json.dumps(occupied()));return 0
    if args.rootinfo:print(json.dumps(rootinfo(args.rootinfo)));return 0
    if not args.run:parser.print_help();return 0
    assert not (OUT/'result.json').exists(),'previous_run_must_be_inspected'
    OUT.mkdir(parents=True,exist_ok=True)
    lock=(ROOT/'run/experiments/a5-ep16-clos-20261207/run.lock').open('a');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    prefix=Path(json.loads((ROOT/'.arcvexa/conda.json').read_text())['prefix']);python=prefix/'bin/python'
    before=[occupied(),peer_check()];(OUT/'before.json').write_text(json.dumps(before,indent=2))
    assert all(x['idle'] and not x['live_operator_pids'] for x in before),'devices_not_idle'
    config=dict(defaults=dict(workload='mc2',operation='dispatch-combine',mode='api',timeout=180,
                hosts=[dict(ssh='local',address='141.62.19.18',root=str(ROOT),python=str(python)),
                       dict(ssh='141.62.19.63',address='141.62.19.63',root=str(ROOT),python=str(python))],
                input=dict(source='synthetic',tokens_per_rank=32,hidden_size=4096,num_experts=16,topk=2,dtype='bfloat16',seed=20261207,weights='uniform',routing=dict(pattern='balanced',distinct_ranks=True)),
                execution=dict(nproc_per_node=8,first_npu=0,master_port=29981,warmup=2,iterations=5,alignment='none')),
                cases=[])
    config['cases']=[dict(name='mc2-'+op+'-t'+str(t),operation=op,input=dict(config['defaults']['input'],tokens_per_rank=t))
                     for t in [32,128] for op in ['dispatch','combine','dispatch-combine']]
    path=OUT/'smoke.json';path.write_text(json.dumps(config,indent=2))
    shell='set -e; source .arcvexa/a5-clos-env.sh; export HCCL_CONNECT_TIMEOUT=120 HCCL_EXEC_TIMEOUT=120; export GLOO_SOCKET_IFNAME=enp35s0f2; '
    # 使用专用SSH配置而不改系统SSH配置，controller原样调用ssh时由显式PATH找到wrapper。
    bindir=OUT/'bin';bindir.mkdir(exist_ok=True)
    wrapper=bindir/'ssh';wrapper.write_text('#!/usr/bin/env bash\nexec /usr/bin/ssh -F '+str(ROOT/'.arcvexa/ssh/clos.conf')+' "$@"\n');wrapper.chmod(0o700)
    shell+='export PATH='+str(bindir)+':$PATH; '
    env=dict(os.environ,ARCVEXA_RUNS_DIR=str(OUT/'workers'))
    def call(argv,label,timeout):
        command=['bash','-c',shell+'exec '+shlex.join(argv)]
        p=subprocess.Popen(command,cwd=ROOT,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,start_new_session=True)
        try:text=p.communicate(timeout=timeout)[0]
        except BaseException:
            os.killpg(p.pid,signal.SIGTERM)
            try:text=p.communicate(timeout=20)[0]
            except subprocess.TimeoutExpired:os.killpg(p.pid,signal.SIGKILL);text=p.communicate(timeout=10)[0]
            (OUT/(label+'.log')).write_bytes(text);raise
        (OUT/(label+'.log')).write_bytes(text)
        return p.returncode,text
    result=dict(status='failed',suite='ep16-balanced-smoke',scope='not ep32-smoke-12',backend='mc2',npu_tests_started=False)
    disabled=[]
    def interrupted(signum,frame):raise RuntimeError('received_signal_'+str(signum))
    for sig in [signal.SIGTERM,signal.SIGINT,signal.SIGHUP]:signal.signal(sig,interrupted)
    try:
        rc,plan=call([str(python),'arcvexa','batch',str(path),'--plan'],'plan',45);assert rc==0,'plan_failed'
        entries=json.loads(plan);assert len(entries)==6 and all(x['world_size']==16 for x in entries),'unexpected_plan'
        disabled.append('local');rootinfo('disable')
        disabled.append('peer');peer_action(['--rootinfo','disable'])
        result['npu_tests_started']=True
        rc,text=call([str(python),'arcvexa','batch',str(path),'--output',str(OUT/'controller')],'batch',1250)
        result['controller_exit_code']=rc
        reports=list((OUT/'controller').glob('*/summary.json'));assert len(reports)==1,'summary_missing'
        records=json.loads(reports[0].read_text())
        cases=[]
        for entry in records:
            ranks=[r for node in entry.get('nodes',[]) for r in node.get('operator_results',[])]
            cases.append(dict(name=entry['case'],status=entry['status'],rank_count=len(ranks),passed_ranks=sum(r.get('status')=='passed' for r in ranks),
                              cleanup_completed=sum(r.get('cleanup')=='completed' for r in ranks),correctness_passed=sum(r.get('correctness',{}).get('passed') is True for r in ranks),
                              samples=sum(len(r.get('samples',[])) for r in ranks),errors=[r.get('error') for r in ranks if r.get('error')][:4]))
        result.update(cases=cases,report_directory=str(reports[0].parent),expected_cases=6)
        assert rc==0 and len(cases)==6 and all(c['status']=='passed' and c['rank_count']==16 and c['passed_ranks']==16 and c['cleanup_completed']==16 and c['correctness_passed']==16 and c['samples']==80 for c in cases),'smoke_not_fully_passed'
        result['status']='passed'
    except Exception as error:result['error']=str(error)
    finally:
        result['restoration']=[]
        for where in reversed(disabled):
            try:result['restoration'].append(rootinfo('restore') if where=='local' else peer_action(['--rootinfo','restore']))
            except Exception as error:result['restoration'].append(dict(where=where,restored=False,error=str(error)))
        try:result['after']=[occupied(),peer_check()]
        except Exception as error:result['after_error']=str(error)
        if len(result.get('after',[]))!=2 or not all(x['idle'] and not x['live_operator_pids'] for x in result['after']):result['status']='failed'
        if len(result['restoration'])!=2 or not all(x.get('restored') for x in result['restoration']):result['status']='failed'
        (OUT/'result.json').write_text(json.dumps(result,indent=2));lock.close()
    print(json.dumps(result,ensure_ascii=True))
    return 0 if result['status']=='passed' else 1

if __name__=='__main__':raise SystemExit(main())
