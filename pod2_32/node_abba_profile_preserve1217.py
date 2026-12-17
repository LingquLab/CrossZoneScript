"""Preserve only this failed zero-capture profiling case; never stop a process."""
import argparse
import datetime
import hashlib
import json
import os
from pathlib import Path

ROOT=Path('/home/cyj/combine32-compare')
CASE='sentinel-16p-bs256-pushonlyabba1217-tokenmajor-profile-mte'


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--node-rank',type=int,choices=(0,1),required=True)
    args=parser.parse_args()
    folder=ROOT/CASE/('node'+str(args.node_rank))
    backup=folder.with_name(folder.name+'.interrupted-bridge-iteration02')
    log=ROOT/'logs'/(CASE+'-node'+str(args.node_rank)+'.log')
    saved_log=log.with_name(log.name+'.interrupted-bridge-iteration02')
    assert not (folder.exists() and backup.exists()),'NEW_CASE_ALREADY_PRESENT'
    source=folder if folder.exists() else backup
    assert source.is_dir() and not source.is_symlink() and (source/'exit').read_text().strip()=='1'
    assert not list(source.glob('rank[0-9][0-9].json')) and not list(source.glob('rank*-phase.npy')),'PARTIAL_CAPTURES_REQUIRE_REVIEW'
    log_source=log if log.exists() else saved_log
    assert log_source.is_file()
    image_roots=set()
    for line in log_source.read_text(errors='replace').splitlines():
        if not line.startswith('{'):continue
        try:row=json.loads(line)
        except json.JSONDecodeError:continue
        cleanup=row.get('image_cleanup',{})
        deferred=cleanup.get('deferred_directory')
        if deferred:
            assert deferred.startswith('/home/cyj/verified32-sentinel/.image-run.')
            image_roots.add(deferred+'/rootfs')
    active=[]
    for path in Path('/proc').iterdir():
        if not path.name.isdigit() or int(path.name)==os.getpid():continue
        try:
            argv=(path/'cmdline').read_bytes().decode(errors='replace').split('\0')[:-1]
            process_root=os.readlink(path/'root').rstrip('/')
            if CASE in argv or str(folder) in argv or process_root in image_roots:active.append(int(path.name))
        except (OSError,PermissionError):continue
    assert not active,'PROFILE_TASK_PROCESSES_STILL_PRESENT'
    if folder.exists():folder.rename(backup)
    if log.exists():
        assert not saved_log.exists()
        log.rename(saved_log)
    record=backup/'interruption.json'
    information=dict(case=CASE,bridge_iteration=2,exit_code=1,reason='Profiling workers terminated by SIGTERM; zero rank records/captures',
        processes_stopped=0,rank_records=0,captures=0,
        preserved_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        run_log_sha256=hashlib.sha256((backup/'run.log').read_bytes()).hexdigest(),
        outer_log_sha256=hashlib.sha256(saved_log.read_bytes()).hexdigest())
    if not record.exists():
        temporary=record.with_suffix('.json.part')
        temporary.write_text(json.dumps(information,indent=2))
        temporary.replace(record)
    else:
        saved=json.loads(record.read_text())
        assert saved['case']==CASE and saved['rank_records']==saved['captures']==0
    print(json.dumps(dict(stage='ABBA_INTERRUPTED_PROFILE_PRESERVED',node_rank=args.node_rank,
        backup=str(backup),processes_stopped=0,task_processes=0,rank_records=0,captures=0)),flush=True)
    return 0


if __name__=='__main__':
    raise SystemExit(main())
