"""执行双机EP16 HCCL；临时移开已备份rootinfo，finally恢复并独立记录路径证据。"""
import argparse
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
import socket
import subprocess
import sys
import time

ROOT=Path('/home/c00996840/ai/ArcVexa')
EXP=ROOT/'run/experiments/a5-ep16-clos-20261207'
INFO=Path('/etc/hccl_rootinfo.json')
PEER='141.62.19.63'

def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()

def occupancy():
    def probe(i):
        try:
            p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(i)],stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE,stderr=subprocess.STDOUT,timeout=8)
            text=p.stdout.decode(errors='replace')
            idle=p.returncode==0 and 'No process in device.' in text and not re.search(r'Process id\s*:',text)
            return dict(device=i,idle=idle)
        except subprocess.TimeoutExpired:return dict(device=i,idle=False,error='timeout')
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:devices=list(pool.map(probe,range(8)))
    return dict(host=socket.gethostname(),devices=devices,idle=all(d['idle'] for d in devices))

def topology(path):
    counts={}
    try:data=json.loads(path.read_text())
    except (ValueError,OSError):return counts
    def visit(value):
        if isinstance(value,dict):
            if 'net_layer' in value:
                key='layer='+str(value['net_layer'])+';type='+str(value.get('net_type','unknown'))
                counts[key]=counts.get(key,0)+1
            for child in value.values():visit(child)
        elif isinstance(value,list):
            for child in value:visit(child)
    visit(data)
    return counts

def resource(action):
    statepath=EXP/'rootinfo-operation.json'
    if action=='disable':
        assert not statepath.exists(),'prior_rootinfo_operation_needs_recovery'
        state=json.loads((EXP/'prepare.json').read_text())['rootinfo']
        assert INFO.is_file() and not INFO.is_symlink() and digest(INFO)==state['sha256'],'rootinfo_changed_since_backup'
        backup=Path(state['backup']);assert backup.is_file() and digest(backup)==state['sha256']
        assert occupancy()['idle'],'devices_not_idle_before_rootinfo_change'
        stat=INFO.stat()
        operation=dict(original_sha256=state['sha256'],backup=str(backup),mode=stat.st_mode & 0o777,uid=stat.st_uid,gid=stat.st_gid,
                       removed=False,restored=False,started_at=datetime.now(timezone.utc).isoformat())
        statepath.write_text(json.dumps(operation,indent=2))
        INFO.unlink()
        operation['removed']=True;statepath.write_text(json.dumps(operation,indent=2))
        return dict(host=socket.gethostname(),removed=True,original_sha256=operation['original_sha256'],backup=str(backup))
    if action=='restore':
        assert statepath.is_file(),'rootinfo_operation_missing'
        operation=json.loads(statepath.read_text())
        backup=Path(operation['backup']);assert digest(backup)==operation['original_sha256']
        if INFO.exists():
            if digest(INFO)!=operation['original_sha256']:
                generated=EXP/'rootinfo-created-during-test.json'
                assert not generated.exists(),'generated_rootinfo_already_saved'
                shutil.copy2(INFO,generated)
                operation['generated_sha256']=digest(generated)
                operation['generated_topology']=topology(generated)
        temporary=INFO.with_name('hccl_rootinfo.json.arcvexa-restore-20261207')
        assert not temporary.exists(),'restore_temporary_exists'
        shutil.copy2(backup,temporary);os.chmod(temporary,operation['mode']);os.chown(temporary,operation['uid'],operation['gid'])
        os.replace(temporary,INFO)
        assert digest(INFO)==operation['original_sha256']
        operation.update(restored=True,restored_at=datetime.now(timezone.utc).isoformat())
        statepath.write_text(json.dumps(operation,indent=2))
        return dict(host=socket.gethostname(),restored=True,sha256=digest(INFO),generated_topology=operation.get('generated_topology',{}))
    if action=='state':
        own=[]
        for entry in Path('/proc').iterdir():
            if not entry.name.isdigit():continue
            try:path=(entry/'exe').resolve()
            except (OSError,RuntimeError):continue
            if str(path).startswith(str(ROOT/'.arcvexa/hccl_test/bin')):own.append(int(entry.name))
        return dict(occupancy=occupancy(),live_owned_hccl_pids=own,rootinfo_exists=INFO.is_file(),rootinfo_sha256=digest(INFO) if INFO.is_file() else None)
    if action=='paths':
        lines=[];layers={};errors=[]
        start=json.loads((EXP/'run-start.json').read_text())['epoch']
        pattern=re.compile(r'(?:net_?layer|net layer|layer id|layer)\s*[\[=: ]+1\b.*CLOS|CLOS.*(?:net_?layer|net layer|layer id|layer)\s*[\[=: ]+1\b',re.I)
        files=[]
        for base in [ROOT/'run/plog',EXP/'plog']:
            if base.is_dir():files.extend(p for p in base.rglob('plog-*.log') if p.stat().st_mtime>=start)
        seen=0
        for path in files:
            seen+=1
            for line in path.read_text(errors='replace').splitlines():
                if pattern.search(line) and len(lines)<8:lines.append(line[:750])
                if '[ERROR]' in line and 'HCCL' in line and len(errors)<6:errors.append(line[:750])
        for path in [INFO,EXP/'rootinfo-created-during-test.json']:
            if path.is_file():layers[str(path.name)]=topology(path)
        report=dict(host=socket.gethostname(),plog_files_scanned=seen,layer1_clos_log_excerpt=lines,topology=layers,first_hccl_errors=errors)
        (EXP/'path-evidence.json').write_text(json.dumps(report,indent=2))
        return report
    raise ValueError('unknown_action')

def peer(action):
    command=shlex.join(['python3',str(Path(__file__).resolve()),'--resource',action])
    p=subprocess.run(['ssh','-n','-F',str(ROOT/'.arcvexa/ssh/clos.conf'),PEER,command],stdin=subprocess.DEVNULL,
                     stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=35)
    (EXP/('peer-'+action+'.log')).write_bytes(p.stdout+p.stderr)
    assert p.returncode==0,'peer_'+action+'_failed'
    return json.loads(p.stdout)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--resource',choices=['disable','restore','state','paths'])
    parser.add_argument('--run',action='store_true',help='显式运行双机16p，默认仅显示帮助')
    args=parser.parse_args()
    os.chdir(ROOT)
    if args.resource:
        print(json.dumps(resource(args.resource)));return 0
    if not args.run:parser.print_help();return 0
    assert socket.gethostname()=='B01-CPU1'
    assert json.loads((EXP/'runtime-ready.json').read_text())['status']=='passed'
    result=dict(status='failed',runs=[],resources=[],restoration=[],npu_tests_started=False)
    lock=(EXP/'run.lock').open('a');fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    (EXP/'run-start.json').write_text(json.dumps(dict(epoch=time.time(),time=datetime.now(timezone.utc).isoformat())))
    disabled=[];active=None
    def interrupted(signum,frame):raise RuntimeError('received_signal_'+str(signum))
    for sig in [signal.SIGTERM,signal.SIGINT,signal.SIGHUP]:signal.signal(sig,interrupted)
    try:
        disabled.append('local');result['resources'].append(resource('disable'))
        disabled.append('peer');result['resources'].append(peer('disable'))
        for op in ['ar','ag','rs','a2a']:
            case=EXP/('without-rootinfo-'+op);case.mkdir(exist_ok=False)
            before=[resource('state'),peer('state')];(case/'before.json').write_text(json.dumps(before,indent=2))
            assert all(x['occupancy']['idle'] and not x['live_owned_hccl_pids'] and not x['rootinfo_exists'] for x in before)
            shell='set -e; ulimit -c 0; source .arcvexa/a5-clos-env.sh; export HCCL_CONNECT_TIMEOUT=120 HCCL_EXEC_TIMEOUT=120; export ASCEND_MODULE_LOG_LEVEL=HCCL=1; '
            argv=['python3','arcvexa','hccl','run','--hostfile','configs/cluster/green-a5-ep16.hosts','--op',op,'--buffsize','64m',
                  '--','-p','8','-b','32k','-e','1m','-f','2','-d','int32','-w','5','-n','10','-c','1']
            shell+='exec '+shlex.join(argv)
            (case/'command.json').write_text(json.dumps(argv))
            with (case/'raw.log').open('wb') as output:
                active=subprocess.Popen(['bash','-c',shell],cwd=ROOT,stdin=subprocess.DEVNULL,stdout=output,stderr=subprocess.STDOUT,start_new_session=True)
                result['npu_tests_started']=True
                try:code=active.wait(timeout=210)
                except subprocess.TimeoutExpired:
                    os.killpg(active.pid,signal.SIGTERM)
                    try:active.wait(timeout=15)
                    except subprocess.TimeoutExpired:os.killpg(active.pid,signal.SIGKILL);active.wait(timeout=10)
                    code=124
                active=None
            after=[resource('state'),peer('state')];(case/'after.json').write_text(json.dumps(after,indent=2))
            text=re.sub(r'\x1b\[[0-9;]*m','',(case/'raw.log').read_text(errors='replace'))
            rows=re.findall(r'^\s*(\d+)\s*\|\s*([0-9.]+)\s*\|\s*([0-9.]+)\s*\|\s*(\w+)\s*$',text,re.M)
            error_lines=[line[:500] for line in text.splitlines() if re.search(r'\[ERROR\]|\bfailed\b|This is an error|BAD TERMINATION|Error:',line,re.I)]
            passed=code==0 and not error_lines and [int(x[0]) for x in rows]==[32768,65536,131072,262144,524288,1048576] and all(x[3]=='success' for x in rows)
            passed=passed and all(x['occupancy']['idle'] and not x['live_owned_hccl_pids'] for x in after)
            entry=dict(operator=op,exit_code=code,correctness_rows=len(rows),passed=passed,error_excerpt=error_lines[:5],all_16_idle_after=all(x['occupancy']['idle'] for x in after))
            (case/'result.json').write_text(json.dumps(entry,indent=2));result['runs'].append(entry)
            assert passed,'native_test_not_passed_'+op
        result['functional_status']='passed'
    except Exception as error:
        result['error']=str(error);result['functional_status']='failed'
    finally:
        if active is not None and active.poll() is None:
            os.killpg(active.pid,signal.SIGTERM)
            try:active.wait(timeout=15)
            except subprocess.TimeoutExpired:os.killpg(active.pid,signal.SIGKILL);active.wait(timeout=10)
        for where in reversed(disabled):
            try:result['restoration'].append(resource('restore') if where=='local' else peer('restore'))
            except Exception as error:result['restoration'].append(dict(where=where,restored=False,error=str(error)))
        try:result['final_state']=[resource('state'),peer('state')]
        except Exception as error:result['final_state']=[];result['final_state_error']=str(error)
        try:result['path_evidence']=[resource('paths'),peer('paths')]
        except Exception as error:result['path_evidence_error']=str(error)
        evidence=result.get('path_evidence',[])
        result['layer1_clos_confirmed']=bool(evidence) and all(bool(x['layer1_clos_log_excerpt']) or any(any(k.startswith('layer=1;type=CLOS') and v>0 for k,v in layer.items()) for layer in x['topology'].values()) for x in evidence)
        restored=len(result['restoration'])==2 and all(x.get('restored') for x in result['restoration'])
        idle=len(result['final_state'])==2 and all(x['occupancy']['idle'] and not x['live_owned_hccl_pids'] for x in result['final_state'])
        if result.get('functional_status')=='passed' and restored and idle:
            result['status']='passed' if result['layer1_clos_confirmed'] else 'functional_passed_path_unverified'
        result['log_directory']=str(EXP)
        (EXP/'clos-result.json').write_text(json.dumps(result,indent=2))
        lock.close()
    print(json.dumps(result,ensure_ascii=True))
    return 0 if result['status']=='passed' else 1

if __name__=='__main__':raise SystemExit(main())
